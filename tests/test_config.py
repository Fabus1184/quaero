from quaero import config


def test_model_ref():
    assert config.model_ref("haiku") == "claude:haiku"
    assert config.model_ref("claude:opus") == "claude:opus"
    assert config.model_ref("or:acme/fast") == "or:acme/fast"


def test_normalize_model():
    assert config.normalize_model("haiku")["name"] == "Claude Haiku"
    custom = config.normalize_model({"id": "claude-x", "name": "X", "desc": "d"})
    assert custom == {"id": "claude-x", "name": "X", "desc": "d"}
    assert config.normalize_model("unknown-model")["name"] == "unknown-model"


def test_load_config_defaults_and_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "missing.toml")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    cfg = config.load_config()
    assert cfg["model"] == "haiku"
    assert [m["id"] for m in cfg["models"]] == ["haiku", "sonnet", "opus"]

    path = tmp_path / "config.toml"
    path.write_text('model = "claude-custom"\nmodels = []\n')
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    cfg = config.load_config()
    assert [m["id"] for m in cfg["models"]] == ["claude-custom"]
    assert cfg["openrouter_api_key"] == "sk-or-test"


def test_broken_config_falls_back_to_defaults(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.toml"
    path.write_text("this is = = not toml")
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    assert config.load_config()["model"] == "haiku"
    assert "ignoring broken config" in capsys.readouterr().err


def test_state_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_PATH", tmp_path / "state" / "state.json")
    assert config.load_state() == {}
    config.save_state({"model": "or:acme/fast"})
    assert config.load_state() == {"model": "or:acme/fast"}
    assert (config.STATE_PATH.stat().st_mode & 0o777) == 0o600  # may hold API keys


def test_search_keys_from_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "missing.toml")
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-x")
    cfg = config.load_config()
    assert cfg["tavily_api_key"] == "tvly-x"
    assert cfg["web_search"] == "auto"


def test_migrate_old_dirs(tmp_path, monkeypatch):
    old = tmp_path / "config" / "btw-llm"
    old.mkdir(parents=True)
    (old / "config.toml").write_text('model = "opus"\n')
    kept = tmp_path / "state" / "quaero"
    kept.mkdir(parents=True)
    (tmp_path / "state" / "btw-llm").mkdir()
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config" / "quaero.toml")
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache" / "quaero")
    monkeypatch.setattr(config, "STATE_PATH", kept / "state.json")
    config.migrate_old_dirs()
    assert (tmp_path / "config" / "quaero.toml").read_text() == 'model = "opus"\n'
    assert not old.exists()
    assert (tmp_path / "state" / "btw-llm").exists()  # never overwrite an existing new folder


def test_migrate_config_folder_to_file(tmp_path, monkeypatch):
    new = tmp_path / "config" / "quaero.toml"
    folder, older = tmp_path / "config" / "quaero", tmp_path / "config" / "btw-llm"
    for d, model in ((folder, "opus"), (older, "haiku")):
        d.mkdir(parents=True)
        (d / "config.toml").write_text(f'model = "{model}"\n')
    (folder / "config.toml").chmod(0o600)
    monkeypatch.setattr(config, "CONFIG_PATH", new)
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache" / "quaero")
    monkeypatch.setattr(config, "STATE_PATH", tmp_path / "state" / "quaero" / "state.json")
    config.migrate_old_dirs()
    assert new.read_text() == 'model = "opus"\n'  # the newer one wins
    assert new.stat().st_mode & 0o777 == 0o600
    assert not folder.exists()
    assert (older / "config.toml").exists()

    # an existing config is never overwritten
    folder.mkdir()
    (folder / "config.toml").write_text('model = "sonnet"\n')
    config.migrate_old_dirs()
    assert new.read_text() == 'model = "opus"\n'
    assert (folder / "config.toml").exists()


def test_write_config_value_keeps_the_rest(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('# my config\nmodel = "opus"\nopenrouter_api_key = ""   # or OPENROUTER_API_KEY\n'
                    '\n[models.x]\nid = "y"\n')
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    config.write_config_value("openrouter_api_key", "sk-or-1")
    config.write_config_value("anthropic_api_key", 'sk-ant-"q"')
    text = path.read_text()
    assert text.startswith('# my config\nmodel = "opus"\n'
                           'openrouter_api_key = "sk-or-1"   # or OPENROUTER_API_KEY\n')
    # a new key lands before the first table, so it stays a top-level setting
    assert text.index("anthropic_api_key") < text.index("[models.x]")
    import tomllib
    parsed = tomllib.loads(text)
    assert parsed["anthropic_api_key"] == 'sk-ant-"q"' and parsed["models"]["x"]["id"] == "y"
    assert path.stat().st_mode & 0o777 == 0o600


def test_move_state_keys(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('exa_api_key = "from-config"\n')
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    state = {"keys": {"anthropic": "sk-ant-1"},
             "web": {"provider": "exa", "keys": {"exa": "old", "tavily": "tv"}}}
    assert config.move_state_keys(state) is True
    assert state == {"web": {"provider": "exa"}}
    import tomllib
    assert tomllib.loads(path.read_text()) == {"exa_api_key": "from-config", "anthropic_api_key": "sk-ant-1",
                                              "tavily_api_key": "tv"}
    assert config.move_state_keys(state) is False
