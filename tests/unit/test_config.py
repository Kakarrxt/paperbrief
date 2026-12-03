import pytest

from paperbrief.config import loader
from paperbrief.config.loader import ConfigError
from paperbrief.llm.presets import PRESETS
from tests.conftest import write_config


def test_preset_fills_every_stage(tmp_path):
    st = loader.load(str(write_config(tmp_path, preset="subscription-cli")))
    assert st.stages["rank"].provider == "codex-cli"
    assert st.stages["edit"].model == "claude-opus-5-5"


def test_stage_override_beats_preset(tmp_path):
    path = write_config(tmp_path, preset="anthropic")
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "models: {preset: anthropic}",
            "models:\n  preset: anthropic\n  brief: {model: anthropic/other, effort: high}",
        ),
        encoding="utf-8",
    )
    st = loader.load(str(path))
    assert st.stages["brief"].model == "anthropic/other"
    assert st.stages["brief"].effort == "high"
    assert st.stages["brief"].parallel == 4


def test_stage_without_provider_is_an_error_not_mock(tmp_path):
    path = write_config(tmp_path)
    models = "models:\n  rank: {model: anthropic/claude-haiku}\n  brief: {model: openai/gpt}"
    path.write_text(path.read_text(encoding="utf-8").replace("models: {preset: mock}", models), encoding="utf-8")
    with pytest.raises(ConfigError, match="models.rank sets no provider"):
        loader.load(str(path))
    explicit = (
        "models:\n  rank: {provider: mock, model: m}\n  brief: {provider: mock, model: m}\n  edit: {enabled: false}"
    )
    path.write_text(path.read_text(encoding="utf-8").replace(models, explicit), encoding="utf-8")
    st = loader.load(str(path))
    assert st.stages["rank"].provider == "mock" and not st.stages["edit"].enabled


def test_unset_model_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="not set"):
        loader.load(str(write_config(tmp_path, preset="free-local")))


def test_unknown_key_is_reported(tmp_path):
    path = write_config(tmp_path, extra="nonsense: 1")
    with pytest.raises(ConfigError, match="nonsense"):
        loader.load(str(path))


def test_bad_time_is_reported(tmp_path):
    path = write_config(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8").replace("schedule: {days:", "schedule: {times: ['7am'], days:"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="HH:MM"):
        loader.load(str(path))


def test_packs_and_journals_resolve(tmp_path):
    path = write_config(
        tmp_path, feeds="  packs: [ml, physics]\n  journals: [Nature Physics, 1476-4687]\n  disable: [JMLR]"
    )
    st = loader.load(str(path))
    names = [f.name for f in st.feeds]
    assert "JMLR" not in names and "Hugging Face trending" in names
    assert any(f.type == "crossref" and f.issn == "1476-4687" for f in st.feeds)
    assert any(f.type == "crossref" and f.query == "Nature Physics" for f in st.feeds)


def test_every_preset_is_valid():
    from paperbrief.config.schema import Stage

    for stages in PRESETS.values():
        for v in stages.values():
            Stage(**v)


def test_profile_file(tmp_path):
    (tmp_path / "profile.md").write_text("I study rocks.", encoding="utf-8")
    path = write_config(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "  description: I study", "  description_file: profile.md\n  description: I study"
        ),
        encoding="utf-8",
    )
    assert "rocks" in loader.load(str(path)).profile_text


def test_env_file_is_loaded(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("PAPERBRIEF_SMTP_PASSWORD=from-dotenv\n", encoding="utf-8")
    loader.load(str(write_config(tmp_path)))
    import os

    assert os.environ["PAPERBRIEF_SMTP_PASSWORD"] == "from-dotenv"
    monkeypatch.delenv("PAPERBRIEF_SMTP_PASSWORD")


def test_duplicate_keys_are_rejected(tmp_path):
    path = write_config(tmp_path, extra="selection: {min_score: 3}")
    with pytest.raises(ConfigError, match="duplicate key 'selection'"):
        loader.load(str(path))
