import pytest
import requests

from flightbot import cli
from flightbot.discord_cleanup import build_plan, fold, run_cleanup
from flightbot.discord_setup import SetupError

from test_discord import FakeDiscord


def chan(cid, name, parent=None, kind=0):
    return {"id": cid, "name": name, "type": kind, "parent_id": parent, "position": 0}


def server():
    return [
        chan("C1", "✈️ FLYDEALS", kind=4), chan("G1", "🟢┃bonnes-affaires", "C1"), chan("G2", "🔥┃gros-deals", "C1"),
        chan("C2", "📚 ARCHIVES & PROMPTS", kind=4), chan("A1", "🧠┃prompt-ancien-projet", "C2"),
        chan("C3", "🔔 Monitors", kind=4), chan("N1", "📢-nike", "C3"), chan("F1", "📢-fnac", "C3"),
        chan("Y1", "📢-aboutyou", "C3"), chan("V1", "vinted", "C3"),
        chan("C4", "Monitors", kind=4), chan("N2", "nike-monitor", "C4"),
        chan("C5", "AZNOMY COP", kind=4),
        chan("GEN", "général"),
    ]


def names(targets):
    return [t.name for t in targets]


# --- plan ------------------------------------------------------------------------------
def test_fold_ignores_case_accents_and_emoji_selector():
    assert fold("Épées") == fold("epees") and fold("🛰️┃Radar") == fold("🛰┃radar")


def test_match_finds_channels_by_name_not_categories(cfg):
    plan = build_plan(server(), cfg, ["nike"], [], False)
    assert sorted(names(plan.targets)) == sorted(["📢-nike", "nike-monitor"]) and not plan.protected


def test_flydeals_and_archives_are_untouchable(cfg):
    cfg.discord.channels["good"] = "G1"
    plan = build_plan(server(), cfg, ["affaires", "gros", "prompt"], [], False)
    assert not plan.targets
    assert set(names(plan.protected)) == {"🟢┃bonnes-affaires", "🔥┃gros-deals", "🧠┃prompt-ancien-projet"}
    # meme en visant la categorie entiere
    plan = build_plan(server(), cfg, [], ["flydeals", "archives"], True)
    assert not plan.targets and len(plan.protected) == 3


def test_category_selector_takes_every_channel_of_the_category(cfg):
    plan = build_plan(server(), cfg, [], ["🔔 monitors"], False)
    assert sorted(names(plan.targets)) == sorted(["📢-aboutyou", "📢-fnac", "📢-nike", "vinted"])


def test_empty_categories_only_for_fully_emptied_ones(cfg):
    plan = build_plan(server(), cfg, ["nike"], [], True)
    cats = [t.name for t in plan.targets if t.kind == "categorie"]
    assert cats == ["Monitors"]  # "🔔 Monitors" garde fnac/aboutyou/vinted ; "AZNOMY COP" etait deja vide : pas touchee
    plan = build_plan(server(), cfg, [], ["🔔 monitors"], True)
    assert [t.name for t in plan.targets if t.kind == "categorie"] == ["🔔 Monitors"]


def test_too_short_or_missing_patterns_are_refused(cfg):
    for bad in (dict(matches=["a"], categories=[]), dict(matches=[], categories=["  "]), dict(matches=[], categories=[])):
        with pytest.raises(SetupError):
            build_plan(server(), cfg, bad["matches"], bad["categories"], False)


# --- execution -------------------------------------------------------------------------
@pytest.fixture
def discord(monkeypatch):
    def install(**kw):
        fake = FakeDiscord(channels=server(), **kw)
        monkeypatch.setattr(requests, "request", fake.request)
        monkeypatch.setattr("flightbot.discord_setup.time.sleep", lambda s: None)
        return fake

    return install


def deleted_ids(fake):
    return [c[1].split("/")[2] for c in fake.calls if c[0] == "DELETE"]


def test_simulation_never_deletes(cfg, discord):
    fake = discord()
    _, res = run_cleanup(cfg, "T", None, ["nike", "fnac"], [], True, confirm=None)
    # 3 salons (📢-nike, nike-monitor, 📢-fnac) + la categorie « Monitors » qui se retrouverait vide
    assert not res.executed and len(res.plan.targets) == 4 and not deleted_ids(fake)


def test_declined_confirmation_deletes_nothing(cfg, discord):
    fake = discord()
    _, res = run_cleanup(cfg, "T", None, ["nike"], [], False, confirm=lambda plan: False)
    assert not res.executed and not deleted_ids(fake) and len(fake.channels) == len(server())


def test_confirmed_deletion_removes_channels_first_then_categories(cfg, discord):
    fake = discord()
    seen = []
    _, res = run_cleanup(cfg, "T", None, ["nike"], [], True, confirm=lambda plan: seen.append(len(plan.targets)) or True)
    assert seen == [3] and res.executed and not res.failed
    ids = deleted_ids(fake)
    assert set(ids[:2]) == {"N1", "N2"} and ids[2] == "C4"  # salons d'abord, puis la categorie devenue vide
    remaining = {c["id"] for c in fake.channels}
    assert {"G1", "G2", "A1", "C1", "C2", "F1", "Y1", "V1", "GEN"} <= remaining  # le reste est intact


def test_failures_are_reported_and_do_not_stop_the_others(cfg, discord):
    fake = discord(deny_delete_ids={"N1"})
    _, res = run_cleanup(cfg, "T", None, ["nike"], [], False, confirm=lambda plan: True)
    assert [t.id for t in res.deleted] == ["N2"] and [t.id for t, _ in res.failed] == ["N1"]
    assert "Gérer les salons" in res.failed[0][1]


# --- commande (CLI) ----------------------------------------------------------------------
@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "TESTTOKEN")


def test_cli_without_yes_is_a_simulation(discord, env, capsys):
    fake = discord()
    code = cli.main(["delete-channels", "--match", "nike"])
    out = capsys.readouterr().out
    assert code == 0 and "Simulation" in out and "📢-nike" in out and not deleted_ids(fake)


def test_cli_yes_requires_a_real_terminal(discord, env, capsys):
    fake = discord()
    code = cli.main(["delete-channels", "--match", "nike", "--yes"])  # stdin de pytest : pas un terminal
    assert code == 2 and "vrai terminal" in capsys.readouterr().err and not fake.calls


class FakeTTY:
    def isatty(self):
        return True


def test_cli_wrong_confirmation_cancels_and_exact_phrase_deletes(discord, env, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", FakeTTY())
    fake = discord()
    monkeypatch.setattr("builtins.input", lambda prompt="": "oui")
    assert cli.main(["delete-channels", "--match", "nike", "--yes"]) == 0
    assert "Annulé" in capsys.readouterr().out and not deleted_ids(fake)

    monkeypatch.setattr("builtins.input", lambda prompt="": "SUPPRIMER 2")
    assert cli.main(["delete-channels", "--match", "nike", "--yes"]) == 0
    assert sorted(deleted_ids(fake)) == ["N1", "N2"]
    assert "Supprimés : 2" in capsys.readouterr().out


def test_cli_refuses_to_run_without_token(monkeypatch, capsys):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.setattr("flightbot.cli.load_dotenv", lambda *a, **k: None)
    assert cli.main(["delete-channels", "--match", "nike"]) == 2
