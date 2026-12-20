import io
import json
import urllib.error
import zipfile
from dataclasses import replace
from unittest.mock import patch

import pytest

from machi.ingest import estat_catalog as catalog
from machi.ingest import fetch_boundary_zip, fetch_table_csv


@pytest.mark.parametrize("year,param", [(2020, "tclass2"), (2025, "tclass3")])
def test_catalog_and_manifest(tmp_path, monkeypatch, year, param):
    pages = [
        f'<a href="/stat-search/files?{param}=abc">01：北海道</a>',
        """
    <article>表番号 3 男女、年齢（5歳階級）別人口 調査年月 公開（更新）日 2026-12-01<a href="/file-download?statInfId=123&amp;fileKind=1">CSV</a></article>
    <article>表番号 8-1 住宅の建て方別一般世帯数 調査年月<a href="/file-download?statInfId=456&amp;fileKind=1">CSV</a></article>""",
    ]
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(pages.pop(0).encode()))
    tables = catalog.resolve_prefecture_tables(year, "1", cache_dir=tmp_path)
    assert catalog.resolve_prefecture_tables(year, "01", cache_dir=tmp_path) == tables
    assert tables["housing"].stat_inf_id == "456"
    with pytest.raises(RuntimeError):
        catalog.resolve_prefecture_tables(year, "99", cache_dir=tmp_path)
    entry = tables["age"]
    content = "1,原数値\n市区町村コード,町丁字コード\n01101,0010".encode("cp932")
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(content))
    f = fetch_table_csv(entry, tmp_path)
    assert not f.from_cache and fetch_table_csv(entry, tmp_path).from_cache
    f.local_path.write_bytes(b"bad")
    assert not fetch_table_csv(entry, tmp_path).from_cache
    assert f.local_path.read_bytes() == content
    assert not fetch_table_csv(replace(entry, published_date="2030-01-01"), tmp_path).from_cache
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(b"<html>"))
    with pytest.raises(ValueError):
        fetch_table_csv(entry, tmp_path, force_download=True)
    assert f.local_path.read_bytes() == content


def test_boundary_cache_expiry_and_damage(tmp_path):
    def fetch():
        return fetch_boundary_zip(2025, "1101", tmp_path)

    with patch(
        "urllib.request.urlopen",
        side_effect=urllib.error.HTTPError("url", 404, "missing", {}, None),
    ) as call:
        assert fetch().status_code == 404
        assert fetch().from_cache and call.call_count == 1
    meta = next(tmp_path.rglob("*.json"))
    meta.write_text(
        json.dumps(dict(json.loads(meta.read_text()), checked_at="2020-01-01T00:00:00+00:00"))
    )
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
        assert not fetch().available
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("test.shp", b"fixture")
    buf.seek(0)
    with patch("urllib.request.urlopen", return_value=buf):
        path = fetch().local_path
    assert fetch().from_cache
    path.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="破損"):
        fetch()
