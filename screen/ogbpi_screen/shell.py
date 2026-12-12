"""The shell (`fo-screen`): picks the screen, hosts the apps, handles taps.

Always-working parts are here: top bar, nav, lock while busy, safety screens,
Menu, double-tap confirm, and sending actions to the core. Apps (Photos,
History, Alerts, System, Settings, ...) are loaded from folders with an
`app.toml` and run guarded: an app that fails closes, raises an amber alert and
is disabled after 3 failures in 10 minutes. Apps draw only inside the two panes;
the shell draws the top bar and nav over them afterwards.
"""

import importlib.util
import json
import os
import time
import traceback

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

from . import checks, kit, review, screens
from .kit import RX0, RX1, SPLIT, Canvas
from .model import clock as real_clock
from .model import session_files

KIT_VERSION = 1
ARM_SECONDS = 3.0
APP_FAILURES = 3
APP_WINDOW = 600

__version__ = "2.0"


class AppSlot:
    def __init__(self, folder, manifest, error=None):
        self.folder = folder
        self.m = manifest or {}
        self.name = self.m.get("name") or os.path.basename(folder)
        self.title = self.m.get("title") or self.name.title()
        self.icon = self.m.get("icon") or "info"
        self.version = self.m.get("version", "?")
        self.menu = self.m.get("menu", True)
        self.error = error          # load or manifest error: greyed in Menu
        self.instance = None
        self.failures = []
        self.disabled = None        # reason, after too many failures

    @property
    def usable(self):
        return not self.error and not self.disabled


def load_manifests(apps_dir, disabled=()):
    slots = {}
    try:
        names = sorted(os.listdir(apps_dir))
    except OSError:
        return slots
    for n in names:
        folder = os.path.join(apps_dir, n)
        mf = os.path.join(folder, "app.toml")
        if not os.path.isfile(mf):
            continue
        err, m = None, {}
        try:
            with open(mf, "rb") as f:
                m = tomllib.load(f) if tomllib else {}
            if m.get("kit", KIT_VERSION) > KIT_VERSION:
                err = f"needs kit {m.get('kit')}"
        except (OSError, ValueError) as e:
            err = f"bad app.toml: {e}"
        slot = AppSlot(folder, m, err)
        if slot.name in disabled:
            slot.disabled = "disabled with ogbpi-app"
        slots[slot.name] = slot
    return slots


class Api:
    """What an app gets from the shell."""

    def __init__(self, shell, slot):
        self.shell = shell
        self.slot = slot
        self.data_dir = os.path.join(shell.data_dir, "apps", slot.name)

    @property
    def status(self):
        return self.shell.status or {}

    def call(self, cmd, **args):
        return self.shell.gate.call(cmd, **args)

    def thumb(self, abs_path, kind="grid"):
        return self.shell.thumb(abs_path, kind)

    def owner_of(self, session):
        return self.shell.owner_of(session)

    def check_of(self, session):
        return self.shell.checks.get(session)

    def checks_dir(self):
        return self.shell.checks_dir()

    def review_sync(self, only=None):
        return self.shell.review_sync(only)

    @property
    def vault_id(self):
        return self.shell.vault_id()

    def open(self, name, **kw):
        self.shell.open_app(name, **kw)

    def home(self):
        self.shell.go_home()

    def alert(self, text, level="amber"):
        self.shell.local_alert(text, level)

    @property
    def local_alerts(self):
        return self.shell.local_alerts

    def dismiss_local(self, i):
        if 0 <= i < len(self.shell.local_alerts):
            self.shell.local_alerts.pop(i)

    @property
    def apps(self):
        return self.shell.apps

    def armed(self, key):
        return self.shell.armed == key


class Ctx:
    """Per-frame view of everything a screen needs."""

    def __init__(self, shell):
        self.status = shell.status or {}
        self.armed = shell.armed
        self.local_alerts = shell.local_alerts
        self.clock = shell.clock
        self.session_thumbs = shell.session_thumbs
        self.owner_of = shell.owner_of
        self.app_status_lines = shell.app_status_lines
        self.background = shell.background or (lambda: None)


class Shell:
    def __init__(self, gate, thumbs=None, apps_dir=None, data_dir="/tmp", clock=None, log=None):
        self.gate = gate
        self.thumbs = thumbs
        self.data_dir = data_dir
        self.clock = clock or real_clock
        self.log = log or (lambda *a: None)
        self.status = None
        self.view = None                 # None = live, else app name
        self.armed = None
        self.armed_at = 0.0
        self.verdict_seen = 0
        self.before_eject = None         # stops readers of the vault (shot checks) first
        self.background = None           # () -> (icon, text, colour): what runs in the background
        self.local_alerts = []
        self.shutting = None             # None, or the core's reply to shutdown
        self.canvas = None
        self._owners = {}
        self._seen = None
        self.checks = {}                 # shot check results by session (boot card)
        disabled = self._disabled_list()
        self.apps = load_manifests(apps_dir, disabled) if apps_dir else {}

    def _disabled_list(self):
        try:
            with open(os.path.join(self.data_dir, "apps-disabled.json")) as f:
                return set(json.load(f))
        except (OSError, ValueError):
            return set()

    # ---- status ------------------------------------------------------------------

    def update(self, status):
        """New status.json. Events (question, card in, run finished) bring the live view back."""
        self.status = status
        if not status:
            return
        qs = tuple(q["id"] for q in status.get("questions") or [])
        run = status.get("run")
        run_key = (run or {}).get("dev"), (run or {}).get("started")
        last_at = ((status.get("last") or [{}])[0]).get("finished_at")
        waiting = tuple(c["dev"] for c in status.get("cards") or [] if c.get("state") == "waiting_for_vault")
        seen = (qs, run_key, last_at, waiting)
        if self._seen is not None and seen != self._seen:
            # Something new happened: show it (a question, a card, a run, a result).
            if qs or run or last_at != self._seen[2] or (waiting and waiting != self._seen[3]):
                self.view = None
        self._seen = seen
        if self.locked():
            self.view = None

    def locked(self):
        return bool(self.status and self.status.get("run"))

    # ---- helpers for screens -------------------------------------------------------

    def vault_path(self):
        v = (self.status or {}).get("vault")
        return v.get("path") if v else None

    def vault_id(self):
        v = (self.status or {}).get("vault")
        return v.get("vault_id") if v else None

    def thumb(self, abs_path, kind="grid"):
        if not self.thumbs:
            return None
        return self.thumbs.get(self.vault_id(), abs_path, kind)

    def session_thumbs(self, session, n):
        vp = self.vault_path()
        if not vp or not session or not self.thumbs:
            return []
        out = []
        for name in session_files(vp, session)[:n * 2]:
            im = self.thumb(os.path.join(vp, session, name))
            if im is not None:
                out.append(im)
            if len(out) >= n:
                break
        return out

    def owner_of(self, session):
        """Latest owner of a session (owner.jsonl on the vault), or None."""
        vp = self.vault_path()
        if not vp or not session:
            return None
        p = os.path.join(vp, session, ".offload", "owner.jsonl")
        try:
            mt = os.stat(p).st_mtime_ns
        except OSError:
            return self._owners.get(session, (None, None))[1]
        cached = self._owners.get(session)
        if cached and cached[0] == mt:
            return cached[1]
        owner = None
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        owner = json.loads(line)["owner"]
                    except (ValueError, KeyError):
                        pass
        except OSError:
            pass
        self._owners[session] = (mt, owner)
        return owner

    def app_status_lines(self):
        lines = []
        for slot in self.apps.values():
            if slot.instance and hasattr(slot.instance, "status_lines") and slot.usable:
                try:
                    lines.extend(slot.instance.status_lines() or [])
                except Exception as e:  # noqa: BLE001 - an app must never break Home
                    self.app_failed(slot, e)
        return lines

    # ---- shot checks ---------------------------------------------------------------------

    def checks_dir(self):
        vid = self.vault_id()
        return os.path.join(self.data_dir, "checks", vid) if vid else None

    def load_checks(self):
        """Read the results on the boot card; raise each new finding once as an alert."""
        d = self.checks_dir()
        self.checks = checks.load_results(d) if d else {}
        if not d:
            return
        seen_file = os.path.join(d, "alerted.json")
        try:
            with open(seen_file) as f:
                seen = set(json.load(f))
        except (OSError, ValueError):
            seen = set()
        new = []
        for key, text, detail in checks.findings(self.checks, (self.status or {}).get("history") or []):
            if key not in seen:
                seen.add(key)
                new.append((text, detail))
        for text, detail in new[-6:]:
            self.local_alert(text, "amber", detail)
        if new:
            try:
                tmp = seen_file + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(sorted(seen), f)
                os.replace(tmp, seen_file)
            except OSError:
                pass

    def review_sync(self, only=None):
        """Marks and check results onto the vault as review notes (only what changed)."""
        v = (self.status or {}).get("vault") or {}
        try:
            return review.sync(self.gate, v.get("path"), self.checks_dir(),
                               os.path.join(self.data_dir, "apps", "photos", "marks"), self.vault_id(), only,
                               (self.status or {}).get("history") or [])
        except (OSError, ValueError) as e:
            self.log("review notes:", e)
            return 0

    def local_alert(self, text, level="amber", detail=""):
        self.local_alerts.append({"level": level, "text": text, "detail": detail, "at": int(time.time()),
                                  "local": True})
        del self.local_alerts[:-20]

    # ---- apps ------------------------------------------------------------------------

    def open_app(self, name, **kw):
        slot = self.apps.get(name)
        if not slot or not slot.usable:
            return
        if self.locked():
            return
        try:
            if slot.instance is None:
                spec = importlib.util.spec_from_file_location(f"ogbpi_app_{name}", os.path.join(slot.folder, "app.py"))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                slot.instance = mod.App(Api(self, slot))
            if hasattr(slot.instance, "opened"):
                slot.instance.opened(**kw)
            self.view = name
        except Exception as e:  # noqa: BLE001
            slot.error = f"failed to load: {e}"
            self.app_failed(slot, e)

    def app_failed(self, slot, e):
        self.log("app", slot.name, "".join(traceback.format_exception(e))[-2000:])
        now = time.time()
        slot.failures = [t for t in slot.failures if now - t < APP_WINDOW] + [now]
        msg = f"{slot.title} app failed: {e}"
        if len(slot.failures) >= APP_FAILURES:
            slot.disabled = "failed 3 times in 10 minutes"
            slot.instance = None
            msg += " (disabled until restart)"
        self.local_alert(msg)
        if self.view == slot.name:
            self.view = None

    def go_home(self):
        self.view = None
        last = ((self.status or {}).get("last") or [{}])[0]
        self.verdict_seen = last.get("finished_at") or self.verdict_seen

    # ---- drawing ----------------------------------------------------------------------

    def render(self):
        if self.armed and time.time() - self.armed_at > ARM_SECONDS:
            self.armed = None
        ctx = Ctx(self)
        c = self._render(ctx)
        self.canvas = c
        return c

    def _render(self, ctx):
        st = self.status
        if self.shutting is not None or (st and st.get("stopping")):
            closed = self.shutting.get("vault_closed") if isinstance(self.shutting, dict) else None
            return screens.s15_shutdown(ctx, closed)
        if not st:
            return screens.no_core(ctx)
        qs = st.get("questions") or []
        if qs:
            return screens.s03_question(ctx, qs[0])
        run = st.get("run")
        if run:
            if run.get("kind") == "reverify":
                return screens.s06_reverify(ctx, run)
            if run.get("phase") == "card_done":
                return screens.s05_card_done(ctx, run)
            return screens.s04_copying(ctx, run)
        if st.get("vault_ejected"):
            return screens.s_vault_out(ctx, st)
        if self.view == "menu":
            return self.menu(ctx)
        if self.view:
            slot = self.apps.get(self.view)
            if slot and slot.usable and slot.instance:
                try:
                    return self.app_frame(ctx, slot)
                except Exception as e:  # noqa: BLE001 - guarded app
                    self.app_failed(slot, e)
            self.view = None
        last = (st.get("last") or [None])[0]
        if last and (last.get("finished_at") or 0) > self.verdict_seen:
            present = {c.get("card_id") for c in st.get("cards") or []}
            done = last.get("refused") or last.get("verdict") == "Green"
            if done and last.get("card_id") not in present:
                # Card pulled after green, or after a refusal that wrote nothing: back to
                # Home (its "Last card" line keeps the result). Red stays until Home is
                # tapped: DO NOT FORMAT has to be seen.
                self.verdict_seen = last["finished_at"]
            else:
                return screens.verdict(ctx, last)
        waiting = [c for c in st.get("cards") or [] if c.get("state") == "waiting_for_vault"]
        if waiting:
            return screens.s02_insert_vault(ctx, waiting[0])
        return screens.s01_home(ctx)

    def app_frame(self, ctx, slot):
        app = slot.instance
        if getattr(app, "fullscreen", False):
            c = Canvas()
            app.draw(c)
            return c
        c = screens.shell(ctx)
        kit.panes(c)
        app.draw(c)
        # The shell's chrome goes on top: apps can't draw over it.
        c2 = screens.shell(ctx)
        c.img.paste(c2.img.crop((0, 0, c2.img.width, kit.s(kit.TOP))), (0, 0))
        c.taps = [t for t in c.taps if t[1] >= kit.TOP] + c2.taps
        nav_name = "Photos" if slot.name == "photos" else "Menu"
        c.rect(RX0 + 2, kit.NAV_Y0 - 4, RX1, kit.H - 8, "surface", r=12)
        c.taps = [t for t in c.taps if not (t[0] >= RX0 and t[1] >= kit.NAV_Y0 - 4)]
        kit.nav(c, nav_name, armed=ctx.armed)
        return c

    def menu(self, ctx):
        """Left: places to go, each with its live state. Right: the two actions. No duplicates of the nav."""
        st = ctx.status
        c = screens.shell(ctx)
        kit.panes(c)
        c.text(20, 50, "MENU", 11, "Bold", fill="muted")
        n_alerts = screens.alert_count(ctx)
        sysd = st.get("system") or {}
        t = sysd.get("temp_c")
        slowing = bool((sysd.get("throttled") or 0) & 0x4)
        start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        today = [h for h in (st.get("history") or []) if h.get("at", 0) >= start and h.get("kind") == "backup"]
        values = {
            "alerts": (f"{n_alerts} to look at" if n_alerts else "All clear", "amber" if n_alerts else "muted"),
            "history": (f"Today: {len(today)} card{'s' if len(today) != 1 else ''}", "muted"),
            "system": ((f"{t:.0f} °C · " if t is not None else "") + ("slowing" if slowing else "OK"),
                       "red" if slowing else "muted"),
        }
        y = 66
        for slot in self.apps.values():
            if not slot.menu or slot.name == "photos" or not slot.usable:
                continue
            val, col = values.get(slot.name, ("", "muted"))
            kit.nav_row(c, y, slot.icon, slot.title, val, ("open", slot.name), value_col=col)
            y += 40
        broken = [s.title for s in self.apps.values() if not s.usable]
        foot = f"OGBpi v{__version__}" + (f" · {', '.join(broken)} off" if broken else "")
        c.text(20, 290, foot, 10, fill="amber" if broken else "muted", max_w=SPLIT - 34)
        # Actions
        card_in = bool(st.get("cards")) and st.get("vault") and not st.get("run")
        kit.button(c, 46, 98, "replay", "Re-verify card", "Card is in · tap" if card_in else "Needs the card in",
                   action=("reverify",) if card_in else None)
        flight_on = bool((st.get("flight") or {}).get("on"))
        armed = ctx.armed == "flight"
        kit.button(c, 106, 158, "flight", "Tap again" if armed else ("Flight on" if flight_on else "Flight off"),
                   f"Tap twice to turn {'off' if flight_on else 'on'}", fill="amber" if armed else "btn",
                   action=("arm", "flight"))
        screens.eject_button(ctx, c, 164, 206)
        kit.nav(c, "Menu", armed=ctx.armed)
        return c

    # ---- taps ---------------------------------------------------------------------------

    def tap(self, x, y, remote=False):
        """A touch (or mirror tap, `remote`) at screen point x, y. Returns True if something changed."""
        self.remote_tap = remote
        if self.canvas is None:
            return False
        action = self.canvas.hit(x, y)
        if action is None:
            if self.armed:
                self.armed = None
                return True
            return False
        return self.act(action)

    def drag(self, x0, y0, x1, y1):
        """A one-finger drag: the open app may use it (the zoomed photo). True if it did."""
        slot = self.apps.get(self.view) if self.view else None
        app = slot.instance if slot else None
        if app is None or not hasattr(app, "drag"):
            return False
        try:
            return bool(app.drag(x0, y0, x1, y1))
        except Exception as e:  # noqa: BLE001 - guarded app
            self.app_failed(slot, e)
            return False

    def act(self, action):
        kind = action[0]
        st = self.status or {}
        if kind == "arm":
            key = action[1]
            if self.armed == key and time.time() - self.armed_at <= ARM_SECONDS:
                self.armed = None
                return self.confirmed(key)
            self.armed = key
            self.armed_at = time.time()
            return True
        self.armed = None
        if kind == "nav":
            where = action[1]
            if where == "home":
                self.go_home()
            elif where == "photos":
                self.open_app("photos")
            elif where == "menu" and not self.locked():
                self.view = "menu"
            return True
        if kind == "open":
            self.open_app(action[1])
            return True
        if kind == "answer":
            r = self.gate.call("answer", id=action[1], choice=action[2], confirm=False)
            self.result(r)
            return True
        if kind == "owner":
            session, user = action[1], action[2]
            r = self.gate.call("set-owner", session=session.split("/", 1)[-1], user=user)
            if r.get("ok"):
                self._owners[session] = (None, user)
            self.result(r)
            return True
        if kind == "reverify":
            self.result(self.gate.call("reverify"))
            return True
        if kind == "app" and self.view:
            slot = self.apps.get(self.view)
            if slot and slot.instance:
                try:
                    slot.instance.tap(action[1:])
                except Exception as e:  # noqa: BLE001
                    self.app_failed(slot, e)
            return True
        return False

    def confirmed(self, key):
        st = self.status or {}
        if key == "flight":
            on = bool((st.get("flight") or {}).get("on"))
            if not on and getattr(self, "remote_tap", False):
                # Flight ON turns Wi-Fi off: it would cut this mirror and SSH, and
                # only the rig's own screen or Ethernet could turn it back off.
                self.local_alert("Flight ON only from the rig's screen", "amber",
                                 "From the mirror it would cut Wi-Fi")
                return True
            self.result(self.gate.call("flight", mode="off" if on else "on"))
        elif key == "infield":
            on = bool((st.get("infield") or {}).get("on", True))
            if not on and getattr(self, "remote_tap", False):
                # In field lets the rig power itself off: nobody may be near it to
                # switch it back on. Only from the rig's own screen.
                self.local_alert("In field only from the rig's screen", "amber",
                                 "From the mirror the rig could power off")
                return True
            self.result(self.gate.call("infield", mode="off" if on else "on"))
        elif key == "power":
            if getattr(self, "remote_tap", False):
                # Nobody may be near the rig to switch it back on.
                self.local_alert("Shut down only from the rig's screen", "amber",
                                 "Over SSH: sudo fo-ctl shutdown")
                return True
            r = self.gate.call("shutdown", force=True)
            if r.get("ok"):
                self.shutting = r.get("result") or {}
            self.result(r)
        elif key == "eject":
            if self.before_eject:
                self.before_eject()
            r = self.gate.call("eject-vault")
            if r.get("ok"):
                self.view = None
            self.result(r)
        elif key.startswith("vault:"):
            qid = int(key.split(":", 1)[1])
            self.result(self.gate.call("answer", id=qid, choice="vault", confirm=True))
        return True

    def result(self, reply):
        if not reply.get("ok"):
            self.local_alert(reply.get("error") or "the core refused", "amber")
