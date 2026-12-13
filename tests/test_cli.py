from pathlib import Path

from fixtures import make_evcc_like_blf
from main import main


def test_cli_converts_and_reports_failure(tmp_path: Path, capsys):
    src = make_evcc_like_blf(tmp_path / "s.blf")
    assert main(["--convert", str(src), "--to", "csv", "--out", str(tmp_path / "o"), "--ids", "EA80000x"]) == 0
    rows = (tmp_path / "o" / "s.csv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1 + 538
    bad = tmp_path / "bad.blf"
    bad.write_bytes(b"LOGG")
    assert main(["--convert", str(bad), "--out", str(tmp_path / "o")]) == 1
    assert "损坏" in capsys.readouterr().out


def test_cli_ascii_groups(tmp_path: Path):
    src = make_evcc_like_blf(tmp_path / "s.blf")
    rc = main(["--convert", str(src), "--to", "txt", "--groups", "1:0EA80000x:Rx", "--timestamps", "--out", str(tmp_path)])
    assert rc == 0
    text = (tmp_path / "s_CAN1_0EA80000x_Rx.txt").read_bytes().decode("utf-8")
    assert text.startswith("[0.000000] [00:00:00.149]# bms :OFF_SIZE_CHABMS_ITEM[176]all[200]\r\n")
