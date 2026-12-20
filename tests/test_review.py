import polars as pl
import pytest

from machi import Machi
from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle
from test_sensitivity import _make_age, _make_hou


def test_unknown_and_scope():
    a, b = [_make_age(400, 20, 5, y, "001001") for y in [2020, 2025]]
    h = _make_hou(2020, "001001")
    prov = ProvenanceBundle("test", 2020, 2025)
    df = build_comparison_table(
        a.with_columns(pl.lit(None, dtype=pl.Int64).alias("pop_age_unknown")),
        h,
        b,
        h,
        provenance=prov,
    ).table
    assert df["child_verdict"][0] == "missing" and df["child_delta_min"][0] is None
    assert df["comparability"][0] == "exploratory"
    for bad in [
        h.clear(),
        pl.concat([h, h]),
        h.with_columns(pl.lit("秘匿地域").alias("suppression_flag")),
    ]:
        with pytest.raises(ValueError):
            build_comparison_table(a, h, b, bad, provenance=prov)


def test_stable_nulls_and_extreme_integers(tmp_path):
    db = Machi.from_dataframe(pl.DataFrame({"x": [None, 1, -(2**63), 1], "unit_id": list("abcd")}))
    q = db.compare().sort("x")
    assert q.head(1)["unit_id"].to_list() == ["b"]
    assert q.head(0).is_empty()
    assert q.to_polars()["unit_id"].to_list() == list("bdca")
    path = db.save(tmp_path / "test.arrow")
    Machi.load(path).save(path)
    path.write_bytes(path.read_bytes()[:-5])
    with pytest.raises(ValueError, match="破損"):
        Machi.load(path)


def test_mode_bounds_and_zero_width():
    a, b = [_make_age(400, 20, 0, y, "001001") for y in [2020, 2025]]
    h = _make_hou(2020, "001001")
    prov = ProvenanceBundle("test", 2020, 2025)

    def run(target):
        return build_comparison_table(a, h, target, h, provenance=prov).table

    assert run(b)["child_verdict"][0] == "unchanged"
    df = run(_make_age(400, 20, 200, 2025, "001001"))
    db = Machi.from_dataframe(df)
    assert db.compare(mode="estimated").filter(score_min=20).count() == 1
    assert db.compare(mode="raw").filter(score_min=20).count() == 0
    assert df["child_estimated_delta"][0] == 20
    assert db.compare().metric == "child_delta_min"
    with pytest.raises(ValueError):
        run(b.with_columns(pl.lit(True).alias("official_imputed")))


def test_parent_set_must_match_and_geometry_must_be_complete():
    from shapely.geometry import box

    parent = _make_age(300, 25, 3, 2020, "0010").with_columns(
        pl.lit(3, dtype=pl.Int64).alias("hierarchy_level"),
        pl.lit("合算地域あり").alias("suppression_flag"),
        pl.lit("001001;001002").alias("merged_from"),
    )
    keys = ["001001", "001002"]
    geom = {
        "27210_" + k: box(140 + i * 0.01, 36, 140 + (i + 1) * 0.01, 36.01)
        for i, k in enumerate(keys)
    }

    def run(count, shapes):
        return build_comparison_table(
            parent,
            _make_hou(2020, "0010"),
            pl.concat([_make_age(150, 10, 1, 2025, k) for k in keys[:count]]),
            pl.concat([_make_hou(2025, k) for k in keys[:count]]),
            provenance=ProvenanceBundle("test", 2020, 2025),
            geoms_base=geom,
            geoms_target=shapes,
        ).table.row(0, named=True)

    assert run(1, geom)["stat_status"] == "uncomparable"
    assert run(1, geom)["child_delta"] is None
    assert run(2, geom)["stat_status"] == "merged"
    assert (
        run(2, {"27210_001001": geom["27210_001001"]})["boundary_status"]
        == "unverified_missing_boundary"
    )


def test_analytic_columns_and_cache_metadata(tmp_path):
    import json

    a, b = [_make_age(400, 20, u, y, "001001") for u, y in [(10, 2020), (100, 2025)]]
    h = _make_hou(2020, "001001")
    prov = ProvenanceBundle("test", 2020, 2025)
    db = Machi.from_dataframe(
        build_comparison_table(a, h, b, h, provenance=prov).table, provenance=prov
    )
    for mode, direction in [
        ("conservative", "indeterminate"),
        ("raw", "unchanged"),
        ("estimated", "increase"),
    ]:
        r = db.compare(mode=mode).to_polars()
        assert r[f"analysis_{mode}_direction"][0] == direction
        assert r["child_delta"][0] == 0
    path = db.save(tmp_path / "cache.arrow")
    side = path.with_suffix(".arrow.meta.json")
    side.write_text(json.dumps(dict(json.loads(side.read_text()), dataset_name="wrong")))
    with pytest.raises(ValueError, match="メタデータ"):
        Machi.load(path)


def test_missing_age_band_and_imputed_title(tmp_path):
    from machi.normalize import parse_age_table

    path = tmp_path / "age.csv"
    for text in [
        "1,【不詳補完値】令和７年国勢調査",
        "1,令和２年国勢調査",
        "1,令和７年国勢調査\n男女,市区町村コード,町丁字コード,総数,0～4歳,5～9歳,10～14歳,30～34歳,35～39歳,40～44歳,年齢「不詳」,（再掲）65歳以上,90～94歳",
    ]:
        path.write_bytes(text.encode("cp932"))
        with pytest.raises(ValueError):
            parse_age_table(path, 2025)


def test_suppression_reverse_reference():
    from machi.normalize import build_common_units

    s = _make_age(200, 10, 0, 2020, "001001").with_columns(
        pl.lit("秘匿地域").alias("suppression_flag"), pl.lit("001002").alias("suppressed_to")
    )
    d = pl.concat([s, _make_age(100, 20, 1, 2020, "001002")])
    with pytest.raises(ValueError, match="逆参照"):
        build_common_units(d, d)
