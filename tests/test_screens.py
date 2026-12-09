# SPDX-License-Identifier: GPL-3.0-or-later

import time
from datetime import date, datetime, timedelta

import pytest
from PIL import Image

from hub import notify, prefs
from hub.screens import SCREENS
from hub.screens import calendar, markets, network, pc, pomodoro, slideshow, steam, timer
from hub.screens.github import GitHubScreen, TokenMissing

SIZES = [(480, 320), (320, 480), (800, 480)]


@pytest.mark.parametrize("cls", SCREENS, ids=lambda cls: cls.id)
def test_every_screen_draws_without_data(cls):
    screen = cls()
    screen.configure({})
    for size in SIZES:
        assert screen.render(*size).size == size
    assert isinstance(screen.status_line(), str)
    assert screen.has_content() in (True, False)
    screen.frame_key()


def test_screen_ids_are_unique():
    ids = [cls.id for cls in SCREENS]
    assert len(ids) == len(set(ids)) and all(ids) and all(cls.name for cls in SCREENS)


def test_field_conditions_point_to_real_fields():
    for cls in SCREENS:
        keys = {f.key for f in cls.fields}
        for f in cls.fields:
            if f.when:
                assert f.when[0] in keys, f"{cls.id}.{f.key}"


# ------------------------------------------------------------ timer
def test_timer_dates():
    assert timer.parse_date("2026-12-31") == datetime(2026, 12, 31)
    assert timer.parse_date(" 2026-12-31  18:30 ") == datetime(2026, 12, 31, 18, 30)
    assert timer.parse_date("31/12/2026 18:30") == datetime(2026, 12, 31, 18, 30)
    assert timer.parse_date("") is None and timer.parse_date("2026-13-40") is None
    assert timer.clock_text(59) == "00:59" and timer.clock_text(3725) == "1:02:05"
    assert timer.date_text(datetime(2026, 12, 31, 18, 30)) == "Thu, 31 Dec 2026 18:30"
    prefs.configure({"clock_12h": True})
    assert timer.date_text(datetime(2026, 12, 31, 18, 30)) == "Thu, 31 Dec 2026 6:30 PM"


def test_timer_countdown_to_a_date():
    screen = timer.TimerScreen()
    assert not screen.has_content() and screen.frame_key() is None
    target = datetime.now() + timedelta(days=3, hours=2)
    screen.configure({"mode": "date", "date": target.strftime("%Y-%m-%d %H:%M")})
    assert screen.has_content() and screen.status_line().startswith("3 days left")
    screen.configure({"mode": "date", "date": (datetime.now() - timedelta(days=2, hours=1)).strftime("%Y-%m-%d %H:%M")})
    assert screen.status_line().startswith("2 days ago")
    screen.run_action("toggle")
    assert not screen.running and not screen.takeover()


def test_timer_runs_ends_and_notifies(silent):
    screen = timer.TimerScreen()
    screen.configure({"mode": "timer", "title": "Tea", "duration": 180})
    assert not screen.has_content() and not screen.takeover()
    screen.run_action("toggle")
    assert screen.running and screen.takeover() and screen.has_content()
    screen.started_at -= 65
    assert screen.status_line().startswith("01:5")
    screen.run_action("toggle")
    paused = screen._elapsed()
    assert not screen.running and screen._elapsed() == paused
    screen.run_action("toggle")
    screen.started_at -= 200
    assert screen._elapsed() == 180 and screen.finished_at is not None and screen.status_line() == "Time is up"
    assert notify.pending.get_nowait() == ("Tea", "Time is up")
    assert screen.takeover() and screen.led_color() == timer.RED
    screen.finished_at = time.monotonic() - timer.ALERT_S - 1
    assert not screen.takeover()
    screen.run_action("toggle")  # starts again from zero
    assert screen.running and screen._elapsed() < 1


def test_timer_without_alert_stays_quiet(silent):
    screen = timer.TimerScreen()
    screen.configure({"mode": "timer", "duration": 5, "alert": False})
    screen.run_action("toggle")
    screen.started_at -= 10
    screen._elapsed()
    assert notify.pending.empty()


def test_stopwatch():
    screen = timer.TimerScreen()
    screen.configure({"mode": "stopwatch"})
    screen.run_action("toggle")
    screen.started_at -= 3725
    assert screen.status_line().startswith("1:02:05") and screen.takeover()
    screen.run_action("reset")
    assert screen._elapsed() == 0 and not screen.running


# ------------------------------------------------------------ pomodoro
def test_pomodoro_cycle_history_and_notice(monkeypatch, tmp_path, silent):
    monkeypatch.setattr(pomodoro, "HISTORY_FILE", tmp_path / "history.json")
    screen = pomodoro.PomodoroScreen()
    screen.history = {}
    screen.configure({"focus_min": 25, "short_min": 5, "long_min": 15, "long_every": 2})
    assert not screen.has_content()
    screen.run_action("toggle")
    assert screen.takeover() and screen.has_content()
    screen.end_at = time.monotonic() - 1  # the focus session ends
    screen._left()
    assert screen.phase == "short" and screen.done == 1 and screen.today() == 1
    assert notify.pending.get_nowait() == ("Pomodoro", "Focus ended. Time for a short break.")
    assert pomodoro.load_history(tmp_path / "history.json") == {date.today().isoformat(): 1}
    screen.run_action("skip")  # back to focus
    screen.end_at = time.monotonic() - 1
    screen._left()
    assert screen.phase == "long" and screen.today() == 2
    screen.run_action("skip")
    screen.run_action("skip")  # a skipped focus session does not count
    assert screen.today() == 2
    screen.run_action("reset")
    assert screen.done == 0 and screen.today() == 2  # the history survives a reset


def test_pomodoro_week_total():
    monday = date(2026, 12, 7)
    history = {"2026-12-06": 9, "2026-12-07": 2, "2026-12-09": 3, "2026-12-13": 1, "2026-12-14": 7}
    assert pomodoro.week_total(history, monday + timedelta(days=2)) == 6
    assert pomodoro.load_history("does-not-exist.json") == {}


# ------------------------------------------------------------ network
def test_network_hosts_and_formats():
    assert network.parse_host("") is None and network.parse_host("  ") is None
    assert network.parse_host("github.com") == ("github.com", 443)
    assert network.parse_host("https://github.com/x/y") == ("github.com", 443)
    assert network.parse_host("192.168.1.1:80") == ("192.168.1.1", 80)
    assert network.fmt_ms(3.21) == "3.2 ms" and network.fmt_ms(33.4) == "33 ms"
    assert network.fmt_speed(578.4) == "578" and network.fmt_speed(82.34) == "82.3" and network.fmt_speed(9.5) == "9.50"


def test_network_latency_history_and_speed_test(monkeypatch):
    monkeypatch.setattr(network, "measure_download", lambda session: 93.0)
    monkeypatch.setattr(network, "measure_upload", lambda session: 9.5)
    screen = network.NetworkScreen()
    screen.configure({"auto_speedtest": False})
    values = iter([30.0, 32.0, None, 34.0])
    current = {}
    monkeypatch.setattr(screen, "_ping", lambda host, port: current["ms"])
    for value in values:
        current["ms"] = value
        screen.update()
    assert screen.error is None and screen.data["history"] == [30.0, 32.0, None, 34.0]
    assert screen.data["loss"] == 25 and screen.data["latency"] == 34.0 and screen.data["jitter"] == 2.0
    assert screen.speed is None
    screen.run_action("speedtest")
    for _ in range(100):
        if screen.speed and not screen.speed_phase:
            break
        time.sleep(0.02)
    assert screen.speed["down"] == 93.0 and screen.speed["up"] == 9.5
    assert screen.render(480, 320).size == (480, 320)


# ------------------------------------------------------------ PC monitor
def lhm_sensor(text, kind, raw, shown):
    return {"Text": text, "Type": kind, "RawValue": raw, "Value": shown, "ImageURL": "images/transparent.png",
            "SensorId": "/x", "Children": []}


def lhm_tree(*hardware):
    return {"Text": "Sensor", "Children": [{"Text": "PC", "ImageURL": "images_icon/computer.png",
                                           "Children": list(hardware)}]}


def lhm_hardware(text, image, hardware_id, **groups):
    return {"Text": text, "ImageURL": f"images_icon/{image}", "HardwareId": hardware_id,
            "Children": [{"Text": name, "ImageURL": f"images_icon/{name.lower()}.png", "Children": sensors}
                         for name, sensors in groups.items()]}


CPU = lhm_hardware("AMD Ryzen 7", "cpu.png", "/amdcpu/0", temperature=[
    lhm_sensor("CCD1 (Tdie)", "Temperature", 55.0, "55,0 °C"), lhm_sensor("Core (Tctl/Tdie)", "Temperature", 61.4, "61,4 °C")])
RADEON = lhm_hardware("AMD Radeon RX 6700 XT", "ati.png", "/gpu-amd/0",
                      temperature=[lhm_sensor("GPU Core", "Temperature", 58.0, "58,0 °C")],
                      load=[lhm_sensor("D3D 3D", "Load", 31.0, "31,0 %"), lhm_sensor("GPU Core", "Load", 34.0, "34,0 %")],
                      data=[lhm_sensor("GPU Memory Used", "SmallData", 3400.0, "3400,0 MB"),
                            lhm_sensor("GPU Memory Total", "SmallData", 12272.0, "12272,0 MB"),
                            lhm_sensor("D3D Shared Memory Used", "SmallData", 120.0, "120,0 MB")])
INTEL = lhm_hardware("Intel(R) UHD Graphics 770", "intel.png", "/gpu-intel-integrated/0",
                     load=[lhm_sensor("D3D 3D", "Load", 7.0, "7,0 %")])
UNKNOWN = lhm_hardware("Mystery", "cpu.png", "/xyz/0", temperature=[lhm_sensor("Temp", "Temperature", 20.0, "20 °C")])


def test_librehardwaremonitor_data():
    result = pc.read_lhm(lhm_tree(UNKNOWN, INTEL, CPU, RADEON))
    assert result["cpu_temp"] == 61.4
    assert result["gpu"] == {"name": "Radeon RX 6700 XT", "load": 34.0, "temp": 58.0, "vram_used": 3400.0,
                             "vram_total": 12272.0}
    integrated = pc.read_lhm(lhm_tree(CPU, INTEL))["gpu"]
    assert integrated == {"name": "UHD Graphics 770", "load": 7.0, "temp": None, "vram_used": 0.0, "vram_total": 0.0}
    assert pc.read_lhm(lhm_tree(UNKNOWN)) == {"cpu_temp": None, "gpu": None} == pc.read_lhm({})


def test_librehardwaremonitor_old_versions_use_the_text():
    def strip(node):
        return {k: ([strip(c) for c in v] if k == "Children" else v) for k, v in node.items()
                if k not in ("Type", "RawValue", "HardwareId", "SensorId")}
    result = pc.read_lhm(strip(lhm_tree(CPU, RADEON)))
    assert result["cpu_temp"] == 61.4 and result["gpu"]["load"] == 34.0 and result["gpu"]["vram_total"] == 12272.0
    assert pc.lhm_megabytes(lhm_sensor("GPU Memory Used", "Data", 3.5, "3,5 GB")) == 3584.0
    assert pc.lhm_number({"RawValue": float("nan"), "Value": "-"}) is None


def test_disks_and_processes():
    from collections import namedtuple
    Part = namedtuple("Part", "device mountpoint fstype opts")
    Usage = namedtuple("Usage", "total used free percent")
    Times = namedtuple("Times", "user system")
    Mem = namedtuple("Mem", "rss")
    parts = [Part("C:\\", "C:\\", "NTFS", "rw,fixed"), Part("D:\\", "D:\\", "", "cdrom"),
             Part("E:\\", "E:\\", "exFAT", "rw,removable"), Part("/dev/loop3", "/snap/core/1", "squashfs", "ro"),
             Part("/dev/sda2", "/", "ext4", "rw"), Part("/dev/sda2", "/home", "ext4", "rw"),
             Part("/dev/sdb1", "/mnt/data", "ext4", "rw")]

    def usage(mount):
        if mount.startswith("E"):
            raise OSError("no card in the reader")
        return Usage(1000, 250, 750, 25.0)
    disks = pc.read_disks(parts, usage)
    assert [d["name"] for d in disks] == ["C:", "/", "data"]  # no drive without media, loop device or repeated disk
    assert disks[0]["free"] == 750 and disks[0]["pct"] == 25.0

    sampler = pc.ProcessSampler()

    def processes(chrome_seconds, game_seconds):
        return [{"pid": 0, "name": "System Idle Process", "cpu_times": Times(9999.0, 0.0), "memory_info": Mem(8)},
                {"pid": 10, "name": "chrome.exe", "cpu_times": Times(chrome_seconds, 0.0), "memory_info": Mem(300)},
                {"pid": 11, "name": "chrome.exe", "cpu_times": Times(1.0, 1.0), "memory_info": Mem(200)},
                {"pid": 20, "name": "game", "cpu_times": Times(game_seconds, 2.0), "memory_info": Mem(900)},
                {"pid": 30, "name": "protected.exe", "cpu_times": None, "memory_info": None}]
    cpu, memory = sampler.read(processes(5.0, 10.0), now=100.0, cores=4)
    assert cpu is None and memory == {"chrome": 500, "game": 900}  # nothing to compare with yet
    cpu, memory = sampler.read(processes(6.0, 14.0), now=102.0, cores=4)
    assert cpu == {"chrome": 12.5, "game": 50.0}  # 1 s and 4 s of CPU in 2 s, on 4 cores
    assert pc.top(cpu, 1) == [("game", 50.0)] and pc.top(memory, 5)[0] == ("game", 900)


def test_pc_pages():
    screen = pc.PcScreen()
    screen.configure({})
    assert screen.page() == 0 and screen.frame_key() == 0
    screen.run_action("page")
    assert screen.page() == 1
    screen.configure({"view": "details"})
    assert screen.page() == 1  # changing the settings forgets the button
    sample = {"disks": [{"name": "C:", "used": 400e9, "total": 500e9, "free": 100e9, "pct": 80.0},
                        {"name": "D:", "used": 950e9, "total": 1000e9, "free": 50e9, "pct": 95.0}],
              "cpu": [("game", 41.5), ("chrome", 3.2)], "memory": [("chrome", 2.4e9), ("game", 1.9e9)]}
    for details in (None, dict(sample, cpu=None), dict(sample, disks=[]), sample):
        screen.data = {"details": details}
        for size in SIZES:
            assert screen.render(*size).size == size
    screen.configure({"view": "both", "page_seconds": 5})
    assert screen.page() in (0, 1)


def test_gpu_from_sysfs(tmp_path):
    device = tmp_path / "card1" / "device"
    (device / "hwmon" / "hwmon3").mkdir(parents=True)
    (tmp_path / "card1-DP-1").mkdir()
    (device / "gpu_busy_percent").write_text("42\n")
    (device / "mem_info_vram_used").write_text(str(2 * 1024 ** 3))
    (device / "mem_info_vram_total").write_text(str(8 * 1024 ** 3))
    (device / "hwmon" / "hwmon3" / "temp1_input").write_text("63000\n")
    assert pc.read_sysfs_gpu(tmp_path) == {"name": "Radeon", "load": 42.0, "temp": 63.0, "vram_used": 2048.0,
                                           "vram_total": 8192.0}
    assert pc.read_sysfs_gpu(tmp_path / "missing") is None


# ------------------------------------------------------------ markets / calendar / github
def test_price_format():
    assert markets.fmt_price(67250.5, "USD") == "$67,250.50"
    assert markets.fmt_price(5.4321, "BRL", decimals=4).endswith("5.4321")
    assert "0.0001" in markets.fmt_price(0.000123, "USD")


def test_calendar_events_and_secret_addresses():
    ics = "\n".join((
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//screen-hub//tests//EN", "BEGIN:VEVENT", "UID:1",
        "DTSTART;TZID=America/Sao_Paulo:20260105T090000", "DTEND;TZID=America/Sao_Paulo:20260105T093000",
        "RRULE:FREQ=DAILY;COUNT=3", "SUMMARY:Standup", "END:VEVENT", "END:VCALENDAR", "")).encode()
    events = calendar.parse_events(ics, datetime(2026, 1, 1), datetime(2026, 2, 1))
    assert len(events) == 3 and events[0]["title"] == "Standup" if "title" in events[0] else len(events) == 3
    urls = calendar.split_urls("https://a.example/secret.ics\n webcal://b.example/x.ics ")
    assert len(urls) == 2
    screen = calendar.CalendarScreen()
    screen.configure({"ics_url": "https://a.example/private-token-123.ics"})
    screen.update()  # cannot be fetched: the message must not contain the address
    assert screen.error and "private-token-123" not in screen.error
    assert not screen.has_content()


def test_github_token_from_the_page(monkeypatch):
    import hub.screens.github as gh
    monkeypatch.setattr(gh, "get_token", lambda: "")
    screen = GitHubScreen()
    with pytest.raises(TokenMissing):
        screen._connect()
    assert screen.describe_error(TokenMissing()) == "Set a token in the GitHub page"
    screen.configure({"token": "  ghp_from_the_page  "})
    screen._connect()
    assert screen.session.headers["Authorization"] == "Bearer ghp_from_the_page"
    assert next(f for f in GitHubScreen.fields if f.key == "token").kind == "secret"


# ------------------------------------------------------------ steam
class SteamAnswer:
    def __init__(self, status, body=None):
        self.status_code, self.body = status, body

    def json(self):
        if self.body is None:
            raise ValueError("not JSON")
        return self.body


def steam_api(me, private=False, calls=None):
    """Stand-in for requests.get: answers the Steam Web API methods used by the screen."""
    def get(url, params=None, timeout=None):
        method = url.rstrip("/").split("/")[-2]
        if calls is not None:
            calls.append(method)
        if method == "header.jpg" or "steamstatic" in url:
            return SteamAnswer(404)
        if params["key"] != "good-key":
            return SteamAnswer(403)
        if method == "ResolveVanityURL":
            found = params["vanityurl"] == "murilo"
            return SteamAnswer(200, {"response": {"success": 1, "steamid": "76561198000000001"} if found
                                     else {"success": 42}})
        if method == "GetPlayerSummaries":
            people = {"76561198000000001": me,
                      "76561198000000002": {"personaname": "Ana", "personastate": 1, "gameextrainfo": "Portal 2",
                                            "gameid": "620"},
                      "76561198000000003": {"personaname": "Zed", "personastate": 0},
                      "76561198000000004": {"personaname": "Bia", "personastate": 3}}
            return SteamAnswer(200, {"response": {"players": [people[i] for i in params["steamids"].split(",")]}})
        if method == "GetFriendList":
            return SteamAnswer(401) if private else SteamAnswer(200, {"friendslist": {"friends": [
                {"steamid": f"7656119800000000{n}"} for n in (2, 3, 4)]}})
        if method == "GetRecentlyPlayedGames":
            return SteamAnswer(200, {"response": {} if private else {"total_count": 1, "games": [
                {"appid": 620, "name": "Portal 2", "playtime_2weeks": 90, "playtime_forever": 1200}]}})
        if method == "GetPlayerAchievements":
            return SteamAnswer(403) if private else SteamAnswer(200, {"playerstats": {"success": True, "achievements": [
                {"apiname": "a", "achieved": 1}, {"apiname": "b", "achieved": 0}, {"apiname": "c", "achieved": 1}]}})
        raise AssertionError(method)
    return get


def test_steam_profile_and_time_texts():
    assert steam.parse_profile(" 76561198000000001 ") == ("id", "76561198000000001")
    assert steam.parse_profile("https://steamcommunity.com/profiles/76561198000000001/") == ("id", "76561198000000001")
    assert steam.parse_profile("https://steamcommunity.com/id/murilo/") == ("name", "murilo")
    assert steam.parse_profile("murilo") == ("name", "murilo") and steam.parse_profile("") == (None, "")
    assert steam.hours_text(45) == "45 min" and steam.hours_text(90) == "1.5 h" and steam.hours_text(7680) == "128 h"
    assert steam.session_text(59) == "0 min" and steam.session_text(83 * 60) == "1 h 23 min"


def test_steam_idle_then_playing(monkeypatch):
    me = {"personaname": "Murilo", "personastate": 1}
    calls = []
    monkeypatch.setattr(steam.requests, "get", steam_api(me, calls=calls))
    screen = steam.SteamScreen()
    screen.configure({"key": "good-key", "profile": "https://steamcommunity.com/id/murilo"})
    screen.update()
    assert screen.error is None and screen.steam_id == "76561198000000001"
    data = screen.data
    assert [p["name"] for p in data["friends"]] == ["Ana", "Bia"]  # in a game first, offline left out
    assert data["recent"][0]["two_weeks"] == 90 and data["achievements"] is None and data["cover"] is None
    assert screen.has_content() and screen.frame_key() is None
    assert screen.status_line() == "Murilo: Online \u00b7 2 friends online"

    me.update(gameextrainfo="Portal 2", gameid="620")
    del calls[:]
    screen.update()
    assert screen.data["achievements"] == (2, 3) and screen.data["total"] == 1200
    assert screen.session_start is not None and screen.frame_key() == 0
    assert "GetFriendList" not in calls and "GetRecentlyPlayedGames" not in calls  # cached between fetches
    assert screen.status_line().startswith("Murilo: Playing Portal 2")
    for size in SIZES:
        assert screen.render(*size).size == size


def test_steam_options(monkeypatch):
    me = {"personaname": "Murilo", "personastate": 1, "gameextrainfo": "Portal 2", "gameid": "620"}
    calls = []
    monkeypatch.setattr(steam.requests, "get", steam_api(me, calls=calls))
    base = {"key": "good-key", "profile": "76561198000000001"}
    screen = steam.SteamScreen()

    screen.configure({**base, "friends_filter": "playing"})
    screen.update()
    assert [p["name"] for p in screen.data["friends"]] == ["Ana"]
    assert screen.status_line().endswith("1 friend playing")

    screen.configure({**base, "lists": "none", "ignore": "Wallpaper Engine, portal 2"})
    del calls[:]
    screen.update()
    assert "GetFriendList" not in calls and "GetPlayerAchievements" not in calls
    assert screen.data["me"]["game"] is None and screen.data["recent"] == [] and screen.data["friends"] is None
    assert not screen.has_content()
    screen.configure({**base, "ignore": "620"})  # the app number also works
    screen.update()
    assert screen.data["me"]["game"] is None and screen.data["recent"] == []

    screen.configure({**base, "friends": False})  # setting of the first version
    assert screen.settings["lists"] == "recent"
    screen.update()
    assert screen.data["friends"] is None and screen.data["me"]["game"] == "Portal 2"

    screen.configure({**base, "lists": "turns"})
    screen.update()
    assert screen.frame_key()[1] in (0, 1) and len(screen._lists(screen.data)) == 2
    screen.configure({**base, "lists": "turns", "large_cover": True, "session": False})
    screen.update()
    assert screen.frame_key() is None  # no list and no session time: nothing changes between fetches
    for options in ({}, {"achievements": False, "total": False}):
        screen.configure({**base, "large_cover": True, **options})
        screen.update()
        for size in SIZES:
            assert screen.render(*size).size == size


def test_steam_private_profile_and_secret_key(monkeypatch):
    monkeypatch.setattr(steam.requests, "get", steam_api({"personaname": "Murilo", "personastate": 0}, private=True))
    screen = steam.SteamScreen()
    screen.configure({"key": "good-key", "profile": "76561198000000001"})
    screen.update()
    assert screen.error is None and screen.data["friends"] is None and screen.data["recent"] is None
    assert not screen.has_content()
    screen.render(480, 320)

    screen.configure({"key": "good-key", "profile": "nobody"})
    screen.update()
    assert screen.error == "Steam profile not found" and screen.data is None
    screen.configure({"key": "wrong-key-123", "profile": "76561198000000001"})
    screen.update()
    assert screen.error == "Invalid Web API key"
    screen.configure({"key": "", "profile": "76561198000000001"})
    screen.update()
    assert screen.error == "Set a Web API key in the Steam page"

    def offline(url, params=None, timeout=None):  # requests puts the address, with the key, in the message
        raise steam.requests.ConnectionError(f"cannot reach {url}?key={params['key']}")
    monkeypatch.setattr(steam.requests, "get", offline)
    screen.configure({"key": "secret-key-456", "profile": "76561198000000001"})
    with pytest.raises(steam.SteamError) as raised:
        screen.fetch()
    assert "secret-key-456" not in str(raised.value) and raised.value.__cause__ is None
    assert next(f for f in steam.SteamScreen.fields if f.key == "key").kind == "secret"


# ------------------------------------------------------------ slideshow
def test_slideshow(tmp_path):
    Image.new("RGB", (1600, 900), (200, 80, 40)).save(tmp_path / "photo 2.jpg")
    Image.new("RGB", (900, 1600), (40, 80, 200)).save(tmp_path / "photo 10.jpg")
    frames = [Image.new("RGB", (60, 60), (i * 20, 0, 0)) for i in range(6)]
    frames[0].save(tmp_path / "anim.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
    (tmp_path / "quote.txt").write_text("Stay hungry, stay foolish.", encoding="utf-8")
    (tmp_path / "broken.png").write_bytes(b"not an image")
    (tmp_path / "notes.docx").write_bytes(b"ignored")

    screen = slideshow.SlideshowScreen()
    assert not screen.has_content()
    screen.configure({"folder": str(tmp_path), "seconds": 3, "fit": "fit"})
    order = []
    for i in range(4):
        screen.pending = 1 if i else 0
        screen.update()
        order.append(screen.slide.path.name)
        assert screen.render(480, 320).size == (480, 320)
    assert order == ["anim.gif", "photo 2.jpg", "photo 10.jpg", "quote.txt"]  # natural order, broken file skipped
    assert screen.has_content() and screen.error is None
    screen.run_action("previous")
    screen.update()
    assert screen.slide.path.name == "photo 10.jpg"
    screen.slide.started -= 3.1  # the time of the slide is over
    screen.update()
    assert screen.slide.path.name == "quote.txt"
    assert screen.render(320, 480).size == (320, 480)  # prepared again for the new size

    screen.configure({"folder": str(tmp_path / "missing")})
    screen.update()
    assert screen.slide is None and screen.problem == "Folder not found"


def test_slideshow_gif_frames(tmp_path):
    frames = [Image.new("RGB", (60, 60), (i * 20, 0, 0)) for i in range(6)]
    frames[0].save(tmp_path / "anim.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
    slide = slideshow.load_slide(tmp_path / "anim.gif", (480, 320), "fill", True)
    assert len(slide.frames) == 6 and abs(slide.total - 0.6) < 0.01
    slide.started = time.monotonic() - 0.25
    assert slide.frame_index() == 2
    assert len(slideshow.load_slide(tmp_path / "anim.gif", (480, 320), "fill", False).frames) == 1


# ------------------------------------------------------------ accent color
def test_accent_color_changes_the_highlights():
    target = datetime.now() + timedelta(days=3)
    prefs.configure({})
    screen = timer.TimerScreen()
    screen.configure({"mode": "date", "date": target.strftime("%Y-%m-%d %H:%M")})
    plain = screen.render(480, 320)
    prefs.configure({"accent": "#f06eb4"})
    tinted = screen.render(480, 320)
    assert (240, 110, 180) in {color for _, color in tinted.getcolors(100000)}
    assert (240, 110, 180) not in {color for _, color in plain.getcolors(100000)}
    for cls in SCREENS:  # every screen still draws with an accent color
        screen = cls()
        screen.configure({})
        assert screen.render(480, 320).size == (480, 320)
