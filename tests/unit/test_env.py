import pytest

from config.env import env_bool, env_float, env_int, env_list, env_str, load_dotenv


def test_load_dotenv_parses_and_never_overrides(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n\nexport FRO_A=1\nFRO_B='quoted value'\nFRO_C=\"double\"\nFRO_D=keep\nnot a pair\n",
        encoding="utf-8",
    )
    for key in ("FRO_A", "FRO_B", "FRO_C"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FRO_D", "original")
    load_dotenv(env_file)
    assert env_str("FRO_A") == "1"
    assert env_str("FRO_B") == "quoted value"
    assert env_str("FRO_C") == "double"
    assert env_str("FRO_D") == "original"


def test_load_dotenv_missing_file_is_a_no_op(tmp_path):
    load_dotenv(tmp_path / "missing.env")


@pytest.mark.parametrize(("raw", "expected"), [("true", True), ("ON", True), ("0", False), ("", False)])
def test_env_bool(monkeypatch, raw, expected):
    monkeypatch.setenv("FRO_FLAG", raw)
    assert env_bool("FRO_FLAG") is expected


def test_env_bool_default_and_invalid(monkeypatch):
    monkeypatch.delenv("FRO_FLAG", raising=False)
    assert env_bool("FRO_FLAG", default=True) is True
    monkeypatch.setenv("FRO_FLAG", "maybe")
    with pytest.raises(ValueError, match="not a boolean"):
        env_bool("FRO_FLAG")


def test_numeric_and_list_helpers(monkeypatch):
    monkeypatch.setenv("FRO_INT", "42")
    monkeypatch.setenv("FRO_FLOAT", "2.5")
    monkeypatch.setenv("FRO_LIST", " a, b ,,c ")
    monkeypatch.setenv("FRO_BLANK", " ")
    assert env_int("FRO_INT", 1) == 42
    assert env_int("FRO_BLANK", 7) == 7
    assert env_float("FRO_FLOAT", 1.0) == 2.5
    assert env_float("FRO_MISSING", 1.5) == 1.5
    assert env_list("FRO_LIST") == ["a", "b", "c"]
    assert env_list("FRO_MISSING", ["x"]) == ["x"]
