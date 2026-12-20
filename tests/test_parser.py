"""Tests for e-Stat small-area CSV parser (2020/2025 schema diffs & hierarchy)."""

from __future__ import annotations

from pathlib import Path

from machi.normalize import parse_age_table, parse_housing_table


def _write_cp932(path: Path, lines: list[str]) -> Path:
    path.write_bytes("\n".join(lines).encode("cp932"))
    return path


def test_parse_age_2020_and_2025_l3_rollup_reconciliation(tmp_path: Path) -> None:
    """Verify dynamic header detection, 2020 vs 2025 schema diff, '-'/'X', and L3 rollup."""
    age_2020 = _write_cp932(
        tmp_path / "age_2020.csv",
        [
            "1,令和2年国勢調査",
            "2,第3表",
            "3,注記",
            "4,人口",
            "5,男女,市区町村コード,町丁字コード,地域階層レベル,秘匿処理,秘匿先情報,合算地域,都道府県名,市区町村名,大字・町名,字・丁目名,総数,0～4歳,5～9歳,10～14歳,30～34歳,35～39歳,40～44歳,年齢「不詳」,（再掲）15歳未満,（再掲）65歳以上",
            '6,"総数","27210","-","1","","","","大阪府","枚方市","","",150,15,10,12,11,12,13,5,37,30',
            '7,"総数","27210","0010","3","","","001001;001002","大阪府","枚方市","テスト町","",50,5,3,4,4,4,4,2,12,10',
            '8,"総数","27210","001001","4","秘匿地域","0010","","大阪府","枚方市","テスト町","一丁目",X,X,X,X,X,X,X,X,X,X',
            '9,"総数","27210","001002","4","秘匿地域","0010","","大阪府","枚方市","テスト町","二丁目",X,X,X,X,X,X,X,X,X,X',
            '10,"総数","27210","0020","2","","","","大阪府","枚方市","単独町","",100,10,7,8,7,8,9,3,25,20',
        ],
    )
    # Fix L3 flag to 合算地域あり on row 7.
    age_2020.write_bytes(
        age_2020.read_bytes()
        .decode("cp932")
        .replace('"0010","3","","","001001;001002"', '"0010","3","合算地域あり","","001001;001002"')
        .encode("cp932")
    )

    df20, totals20, rep20 = parse_age_table(age_2020, 2020)
    assert len(totals20) == 1
    assert len(rep20) == 1 and rep20[0].ok and rep20[0].diff == 0
    # Atomic rows should be L3(0010) and L2(0020), excluding absorbed L4 children.
    assert set(df20["raw_key"].to_list()) == {"27210_0010", "27210_0020"}
    r0020 = df20.filter(df20["raw_key"] == "27210_0020").row(0, named=True)
    assert r0020["pop_0_9"] == 17
    assert r0020["pop_0_14"] == 25
    assert r0020["pop_30_44"] == 24
    assert r0020["pop_65_plus"] == 20
    assert r0020["pop_known_age"] == 97

    # 2025 adds `政令市・郡・振興局名` and uses '-' for empty strings & zeros.
    age_2025 = _write_cp932(
        tmp_path / "age_2025.csv",
        [
            "1,【原数値】令和7年国勢調査",
            "2,第3表",
            "3,注記",
            "4,人口",
            "5,男女,市区町村コード,町丁字コード,地域階層レベル,秘匿処理,秘匿先情報,合算地域,都道府県名,政令市・郡・振興局名,市区町村名,大字・町名,字・丁目名,総数,0～4歳,5～9歳,10～14歳,30～34歳,35～39歳,40～44歳,年齢「不詳」,（再掲）15歳未満,（再掲）65歳以上",
            '6,"総数","27210","-","1","","","","大阪府","-","枚方市","-","-",160,18,12,10,13,13,14,-,40,32',
            '7,"総数","27210","0010","3","","","","大阪府","-","枚方市","テスト町","-",55,6,4,3,5,5,5,-,13,11',
            '8,"総数","27210","001001","4","","","","大阪府","-","枚方市","テスト町","一丁目",30,3,2,2,3,3,2,-,7,6',
            '9,"総数","27210","001002","4","","","","大阪府","-","枚方市","テスト町","二丁目",25,3,2,1,2,2,3,-,6,5',
            '10,"総数","27210","0020","2","","","","大阪府","-","枚方市","単独町","-",105,12,8,7,8,8,9,-,27,21',
            '11,"男","27210","0020","2","","","","大阪府","-","枚方市","単独町","-",50,6,4,3,4,4,4,-,13,10',
        ],
    )
    df25, _, rep25 = parse_age_table(age_2025, 2025)
    assert len(rep25) == 1 and rep25[0].ok and rep25[0].diff == 0
    # Row 11 (男) must be excluded; L3 (0010) must be excluded because it is NOT 合算地域あり.
    assert set(df25["raw_key"].to_list()) == {"27210_001001", "27210_001002", "27210_0020"}
    assert df25.filter(df25["raw_key"] == "27210_0020")["pop_age_unknown"][0] == 0


def test_parse_housing_table_reconciliation(tmp_path: Path) -> None:
    hou = _write_cp932(
        tmp_path / "hou.csv",
        [
            "1,令和7年国勢調査",
            "2,第8-1表",
            "3,注記",
            "4,注記2",
            "5,一般世帯数",
            "6,市区町村コード,町丁字コード,地域階層レベル,秘匿処理,秘匿先情報,合算地域,都道府県名,政令市・郡・振興局名,市区町村名,大字・町名,字・丁目名,総数,うち住宅に住む一般世帯,うち主世帯,一戸建,長屋建,共同住宅,その他",
            '7,"13224","-","1","","","","東京都","-","多摩市","-","-",100,98,95,60,5,30,-',
            '8,"13224","0010","2","","","","東京都","-","多摩市","サンプル","-","100",98,95,60,5,30,-',
        ],
    )
    df, _, rep = parse_housing_table(hou, 2025)
    assert len(df) == 1
    assert rep[0].ok and rep[0].total_l1 == 100
    assert df["hh_detached"][0] == 60
    assert df["hh_apartment"][0] == 30
    assert df["hh_other"][0] == 0
