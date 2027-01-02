"""scripts/test.py: kegagalan di satu file tidak boleh hilang."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("run_tests", ROOT / "scripts" / "test.py")
run_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_tests)


def test_failure_is_reported(tmp_path, monkeypatch, capsys):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_ok():\n    pass\n")
    monkeypatch.setattr(run_tests, "ROOT", tmp_path)
    assert run_tests.main([]) == 0
    (tmp_path / "tests" / "test_b.py").write_text("def test_salah():\n    assert 1 == 2\n")
    assert run_tests.main([]) == 1
    out = capsys.readouterr().out
    assert "1 test lolos di 2 file" in out and "GAGAL: test_b.py" in out and "assert 1 == 2" in out


def test_slow_files_exist_and_go_first():
    files = run_tests.ordered(list((ROOT / "tests").glob("test_*.py")))
    assert tuple(f.stem for f in files[:len(run_tests.SLOW)]) == run_tests.SLOW
