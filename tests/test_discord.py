import pytest
import requests

from flightbot import notify
from flightbot.analyze import TIER_ERROR, TIER_GOOD, TIER_GREAT
from flightbot.cli import sample_deals
from flightbot.config import ConfigError, parse_config
from flightbot.discord_setup import (
    INVITE_PERMISSIONS,
    SetupError,
    run_setup,
    use_discord_channels,
    write_ids,
)

from conftest import make_deal_for_tier  # noqa: F401  (fixture helper)


class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body if body is not None else {}
        self.text = str(self._body)

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self._body


class FakeDiscord:
    """Mini serveur Discord en memoire (guildes, salons) branche sur requests.request."""

    def __init__(self, guilds=None, channels=None, deny_create=False, deny_delete_ids=()):
        self.guilds = guilds if guilds is not None else [{"id": "G1", "name": "Mon serveur"}]
        self.channels = list(channels or [])
        self.deny_create = deny_create
        self.deny_delete_ids = set(deny_delete_ids)
        self.calls = []
        self._next = 1000

    def request(self, method, url, json=None, headers=None, timeout=None):
        assert headers["Authorization"].startswith("Bot ")
        path = url.split("/api/v10", 1)[1]
        self.calls.append((method, path, json))
        if method == "GET" and path == "/users/@me":
            return Resp(200, {"id": "B1", "username": "Fly Deals"})
        if method == "GET" and path == "/oauth2/applications/@me":
            return Resp(200, {"id": "APP42"})
        if method == "GET" and path == "/users/@me/guilds":
            return Resp(200, self.guilds)
        if method == "GET" and path.endswith("/channels"):
            return Resp(200, self.channels)
        if method == "POST" and path.endswith("/channels"):
            if self.deny_create:
                return Resp(403, {"code": 50013})
            self._next += 1
            chan = {"id": str(self._next), "position": len(self.channels), **json}
            self.channels.append(chan)
            return Resp(201, chan)
        if method == "PATCH" and path.startswith("/channels/"):
            cid = path.split("/")[2]
            chan = next(c for c in self.channels if c["id"] == cid)
            chan.update(json)
            return Resp(200, chan)
        if method == "DELETE" and path.startswith("/channels/"):
            cid = path.split("/")[2]
            if cid in self.deny_delete_ids:
                return Resp(403, {"code": 50013})
            chan = next(c for c in self.channels if c["id"] == cid)
            self.channels.remove(chan)
            return Resp(200, chan)
        return Resp(404, {})

    def mutations(self):
        return [c for c in self.calls if c[0] in ("POST", "PATCH", "DELETE")]


@pytest.fixture
def discord(monkeypatch):
    def install(**kw):
        fake = FakeDiscord(**kw)
        monkeypatch.setattr(requests, "request", fake.request)
        monkeypatch.setattr("flightbot.discord_setup.time.sleep", lambda s: None)
        return fake

    return install


# --- setup-discord ----------------------------------------------------------------
def test_setup_without_server_gives_invite_link(cfg, discord):
    discord(guilds=[])
    with pytest.raises(SetupError) as exc:
        run_setup(cfg, "TOKEN")
    msg = str(exc.value)
    assert "client_id=APP42" in msg and f"permissions={INVITE_PERMISSIONS}" in msg and "scope=bot" in msg
    assert "TOKEN" not in msg  # le token n'est jamais affiche


def test_setup_creates_one_category_and_four_channels(cfg, discord):
    fake = discord(channels=[{"id": "1", "type": 0, "name": "general", "position": 0}])
    name, ids = run_setup(cfg, "TOKEN")
    assert name == "Mon serveur" and set(ids) == {"good", "great", "error", "status"}

    created = [c for c in fake.channels if c["id"] != "1"]
    cat = next(c for c in created if c["type"] == 4)
    assert cat["name"] == cfg.discord.category
    texts = [c for c in created if c["type"] == 0]
    assert len(texts) == 4 and all(c["parent_id"] == cat["id"] and c["topic"] for c in texts)
    assert [c["name"] for c in texts] == ["🟢┃bonnes-affaires", "🔥┃gros-deals", "🚨┃jackpot-à-ne-pas-rater", "🛰️┃radar"]
    # le salon existant n'a pas ete touche
    assert next(c for c in fake.channels if c["id"] == "1") == {"id": "1", "type": 0, "name": "general", "position": 0}
    assert not any(m[0] == "DELETE" for m in fake.calls)


def test_setup_is_idempotent_and_reuses_existing_by_name_or_id(cfg, discord):
    fake = discord()
    _, ids = run_setup(cfg, "TOKEN")
    n_channels = len(fake.channels)
    fake.calls.clear()

    # 2e passage sans IDs en config : retrouve tout par le nom, ne cree rien
    _, ids2 = run_setup(cfg, "TOKEN")
    assert ids2 == ids and len(fake.channels) == n_channels and not fake.mutations()

    # 3e passage avec IDs en config, meme si l'utilisateur a renomme un salon : retrouve par ID
    cfg.discord.channels.update(ids)
    next(c for c in fake.channels if c["id"] == ids["good"])["name"] = "mon-nom-perso"
    _, ids3 = run_setup(cfg, "TOKEN")
    assert ids3 == ids and len(fake.channels) == n_channels


def test_setup_updates_only_changed_topics(cfg, discord):
    fake = discord()
    run_setup(cfg, "TOKEN")
    cfg.thresholds.great_pct = 45  # change la description des salons good et great
    fake.calls.clear()
    run_setup(cfg, "TOKEN")
    patches = [m for m in fake.mutations() if m[0] == "PATCH"]
    assert len(patches) == 2 and not [m for m in fake.mutations() if m[0] == "POST"]


def test_setup_dry_run_creates_nothing(cfg, discord):
    fake = discord()
    _, ids = run_setup(cfg, "TOKEN", dry_run=True)
    assert not fake.mutations() and set(ids.values()) == {"(a creer)"}


def test_setup_explains_missing_permission(cfg, discord):
    discord(deny_create=True)
    with pytest.raises(SetupError, match="Gérer les salons"):
        run_setup(cfg, "TOKEN")


def test_setup_with_several_servers_requires_guild_id(cfg, discord):
    discord(guilds=[{"id": "G1", "name": "A"}, {"id": "G2", "name": "B"}])
    with pytest.raises(SetupError, match="--guild-id"):
        run_setup(cfg, "TOKEN")
    name, _ = run_setup(cfg, "TOKEN", guild_id="G2")
    assert name == "B"


# --- ecriture de config.yaml --------------------------------------------------------
CONFIG = """\
channels: [discord_webhook, email]  # canaux

discord:
  category: "✈️ FLYDEALS"
  channels:
    good: ""     # commentaire 1
    great: ""
    error: "123"
    status: ""   # commentaire 4

thresholds:
  good_pct: 25
"""


def test_write_ids_keeps_comments_and_other_blocks(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(CONFIG, encoding="utf-8")
    write_ids(p, {"good": "11", "great": "22", "error": "33", "status": "44"})
    out = p.read_text(encoding="utf-8")
    assert 'good: "11"  # commentaire 1' in out and 'error: "33"' in out and 'status: "44"  # commentaire 4' in out
    assert "good_pct: 25" in out and out.startswith("channels: [discord_webhook, email]  # canaux")


def test_write_ids_fails_loudly_if_block_missing(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("channels: [email]\n", encoding="utf-8")
    with pytest.raises(SetupError):
        write_ids(p, {"good": "1"})


def test_use_discord_channels_swaps_webhook_and_is_idempotent(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(CONFIG, encoding="utf-8")
    assert use_discord_channels(p) is True
    assert "channels: [discord_channels, email]  # canaux" in p.read_text(encoding="utf-8")
    assert use_discord_channels(p) is False


# --- config -------------------------------------------------------------------------
def test_discord_config_block_is_validated():
    base = {"origins": ["LYS"], "destinations": [{"code": "BCN"}]}
    cfg = parse_config({**base, "discord": {"channels": {"good": 123456789012345678, "error": "9"}}})
    assert cfg.discord.channels == {"good": "123456789012345678", "great": "", "error": "9", "status": ""}
    with pytest.raises(ConfigError):
        parse_config({**base, "discord": {"channels": {"vip": "1"}}})
    with pytest.raises(ConfigError):
        parse_config({**base, "discord": {"colour": "red"}})


# --- DiscordChannels : un salon par niveau ------------------------------------------
IDS = {"good": "C-GOOD", "great": "C-GREAT", "error": "C-ERR", "status": "C-STATUS"}


def capture(monkeypatch):
    posts = []

    def fake_post(url, json=None, headers=None, timeout=None):
        posts.append((url.rsplit("/channels/", 1)[1].split("/")[0], json, headers))
        return Resp(200, {})

    monkeypatch.setattr(requests, "post", fake_post)
    return posts


def test_each_tier_goes_to_its_own_channel(cfg, monkeypatch):
    posts = capture(monkeypatch)
    deals = [make_deal_for_tier(cfg, t) for t in (TIER_GOOD, TIER_GREAT, TIER_ERROR, TIER_GOOD)]
    notify.DiscordChannels("TOKEN", IDS, user_id="42").send_deals(deals, cfg)
    by_channel = {cid: payload for cid, payload, _ in posts}
    assert set(by_channel) == {"C-GOOD", "C-GREAT", "C-ERR"}
    assert len(by_channel["C-GOOD"]["embeds"]) == 2 and len(by_channel["C-GREAT"]["embeds"]) == 1
    assert all(h["Authorization"] == "Bot TOKEN" for _, _, h in posts)
    # seul le jackpot reel mentionne l'utilisateur
    assert "<@42>" in by_channel["C-ERR"]["content"]
    assert "<@42>" not in by_channel["C-GOOD"]["content"] and "<@42>" not in by_channel["C-GREAT"]["content"]


def test_sample_deals_cover_all_three_channels_without_pinging(cfg, monkeypatch):
    posts = capture(monkeypatch)
    notify.DiscordChannels("TOKEN", IDS, user_id="42").send_deals(sample_deals(cfg), cfg)
    assert {cid for cid, _, _ in posts} == {"C-GOOD", "C-GREAT", "C-ERR"}
    assert all("<@42>" not in p["content"] and "FICTIF" in p["content"] for _, p, _ in posts)


def test_text_goes_to_status_channel_and_missing_channel_is_reported(cfg, monkeypatch):
    posts = capture(monkeypatch)
    ch = notify.DiscordChannels("TOKEN", IDS)
    ch.send_text("scan interrompu")
    assert posts[0][0] == "C-STATUS" and posts[0][1]["content"] == "scan interrompu"

    partial = notify.DiscordChannels("TOKEN", {"good": "C-GOOD", "error": "C-ERR"})
    posts.clear()
    with pytest.raises(notify.NotifyError, match="great"):
        partial.send_deals([make_deal_for_tier(cfg, TIER_GREAT), make_deal_for_tier(cfg, TIER_GOOD)], cfg)
    assert [cid for cid, _, _ in posts] == ["C-GOOD"], "les autres niveaux partent quand meme"


def test_permission_error_has_a_hint(cfg, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp(403, '{"code": 50013}'))
    with pytest.raises(notify.NotifyError, match="pas le droit"):
        notify.DiscordChannels("TOKEN", IDS).send_text("x")


def test_build_notifiers_for_discord_channels():
    ns, problems = notify.build_notifiers(["discord_channels"], {"DISCORD_BOT_TOKEN": "t"}, IDS)
    assert [n.name for n in ns] == ["discord_channels"] and not problems
    _, problems = notify.build_notifiers(["discord_channels"], {}, IDS)
    assert "DISCORD_BOT_TOKEN" in problems[0]
    _, problems = notify.build_notifiers(["discord_channels"], {"DISCORD_BOT_TOKEN": "t"}, {"good": "", "great": "", "error": ""})
    assert "setup-discord" in problems[0]


def test_tier_labels_are_the_new_names():
    assert notify.TIER_STYLE[TIER_GOOD][1] == "Bonne affaire"
    assert notify.TIER_STYLE[TIER_GREAT][1] == "Gros deal"
    assert notify.TIER_STYLE[TIER_ERROR][1].startswith("JACKPOT")
