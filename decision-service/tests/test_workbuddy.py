import json

import pytest

from workbuddy_offline import URL, activate


@pytest.fixture
def settings(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {
        "revmoment-decision": {"url": URL, "headers": {"Authorization": "old"}},
        "revmoment-semantic": {"url": "http://127.0.0.1:8765/mcp"},
    }}, indent=4))
    return config, tmp_path / "offline.bak"


@pytest.mark.parametrize("mode", ["reevaluate", "trace", "review"])
def test_native_connection(settings, mode):
    config, backup = settings
    original = config.read_bytes()
    with pytest.raises(KeyboardInterrupt):
        with activate(mode, "a" * 64, config, backup):
            assert backup.read_bytes() == original
            assert config.stat().st_mode & 0o077 == backup.stat().st_mode & 0o077 == 0
            assert json.loads(config.read_bytes())["mcpServers"] == {
                "revmoment-" + mode: {"type": "streamable-http", "url": URL,
                                      "headers": {"Authorization": "Bearer " + "a" * 64}}
            }
            raise KeyboardInterrupt
    assert config.read_bytes() == original and not backup.exists()


def test_preserve_concurrent_change(settings):
    config, backup = settings
    original = config.read_bytes()
    with pytest.raises(RuntimeError, match="另有修改"):
        with activate("review", "a" * 64, config, backup):
            config.write_text("{}")
    assert config.read_text() == "{}" and backup.read_bytes() == original


def test_never_replace_unrelated_servers(settings):
    config, backup = settings
    data = json.loads(config.read_bytes())
    data["mcpServers"]["other"] = {}
    config.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="本机双服务"):
        with activate("review", "a" * 64, config, backup):
            pytest.fail()
    assert json.loads(config.read_bytes()) == data and not backup.exists()


def test_hotel_provisioning(tmp_path, monkeypatch):
    import prepare_local
    from local_profiles import hotels, select

    root = tmp_path / ".local"
    monkeypatch.setattr(prepare_local, "LOCAL", root)
    root.mkdir()
    db = root / "database.json"
    db.write_text("{}")
    prepare_local.generate(38)
    assert select(hotels(root), None).id == 38
    before = {f: f.read_bytes() for f in root.glob("*.json")}
    for number in (0, -1, 2**31):
        with pytest.raises(ValueError):
            prepare_local.generate(number)
    for number, port in [(None, None), (38, None), (39, 8765), (39, 8768), (39, 65536)]:
        with pytest.raises(SystemExit):
            prepare_local.generate(number, port)
    prepare_local.generate(39, 8877)
    configured = hotels(root)
    assert set(configured) == {38, 39} and configured[39].port == 8877
    assert all(f.read_bytes() == data for f, data in before.items())
    assert all(f.stat().st_mode & 0o077 == 0 for f in root.rglob("*.json") if f != db)
    for n in (None, 35):
        with pytest.raises(SystemExit, match="hotel-id"):
            select(configured, n)
    file = configured[39].path / "client-business-review.json"
    file.write_bytes((root / file.name).read_bytes())
    with pytest.raises(ValueError, match="授权"):
        hotels(root)


def test_legacy_install_add_hotel(tmp_path, monkeypatch):
    import prepare_local
    from local_profiles import hotels
    from decision_service.api import load_profiles

    monkeypatch.setattr(prepare_local, "LOCAL", tmp_path)
    prepare_local.generate()
    old_client = tmp_path / "client-business-live.json"
    legacy = json.loads(old_client.read_bytes())
    legacy.pop("semantic_port")
    old_client.write_text(json.dumps(legacy))
    prepare_local.generate(38)
    first, second = hotels(tmp_path).values()
    assert (first.id, first.port, second.id, second.port) == (35, 8765, 38, 8766)
    assert first.credentials("live") == legacy
    file = first.path / "profiles.json"
    with pytest.raises(ValueError):
        load_profiles(file, file)
    all_profiles = load_profiles(file, second.path / "profiles.json")
    assert {p.hotel for p in all_profiles.values() if p.env == "synthetic"} == {35}
    assert {p.hotel for p in all_profiles.values() if p.env == "business"} == {35, 38}


def test_server_identity(tmp_path, monkeypatch):
    import prepare_local
    from decision_service.api import load_profiles

    monkeypatch.setattr(prepare_local, "LOCAL", tmp_path)
    for invalid in ("", " ", "agent\n", "x" * 101):
        with pytest.raises(ValueError):
            prepare_local.generate(35, actor=invalid)
    prepare_local.generate(35, actor="pricing-server")
    profiles = load_profiles(tmp_path / "profiles.json").values()
    assert {p.actor for p in profiles if p.env == "business"} == {"pricing-server"}
    assert {p.actor for p in profiles if p.env == "synthetic"} == {"local-demo"}
    with pytest.raises(SystemExit, match="已配置"):
        prepare_local.generate(35, actor="other")
