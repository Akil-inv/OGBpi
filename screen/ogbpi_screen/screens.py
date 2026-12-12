"""The shell's safety screens (S1-S9, S15): drawn from status.json only.

Each function takes the view context and returns a kit.Canvas with its tap
regions. Green/red always comes from the core's verdict in status.json.
"""

import time

from . import checks, kit
from .kit import CX, RX0, RX1, SPLIT, W, H, Canvas, gb, count
from .model import hm


# --- shared pieces -------------------------------------------------------------------

def short_id(card_id):
    """'exfat-1A2B3C4D-64000000000' → '1A2B-3C4D'."""
    parts = (card_id or "").split("-")
    sid = parts[1] if len(parts) >= 3 else (card_id or "")
    return f"{sid[:4]}-{sid[4:8]}" if len(sid) >= 8 else sid


def vault_chip(st):
    v = st.get("vault")
    if not v:
        return "No vault", "none"
    usable = v.get("usable", 0)
    size = v.get("size") or 1
    need = (st.get("run") or {}).get("bytes_to_copy", 0) or 0
    if usable < need or usable < 0.02 * size:
        level = "red"
    elif usable < 0.10 * size:
        level = "amber"
    else:
        level = "green"
    return gb(usable), level


def temp_chip(st):
    sysd = st.get("system") or {}
    t = sysd.get("temp_c")
    thr = sysd.get("throttled") or 0
    if thr & 0x4:
        return ("red", f"{t:.0f}°" if t else "hot")
    if t and t >= 70:
        return ("amber", f"{t:.0f}°")
    return None


def alert_count(ctx):
    return len(ctx.status.get("alerts") or []) + len(ctx.local_alerts)


def shell(ctx, bg="bg"):
    st = ctx.status
    c = Canvas(bg)
    vault, level = vault_chip(st)
    zone, now = ctx.clock()
    inf = st.get("infield") or {}
    kit.top_bar(c, vault=vault, level=level, flight=bool((st.get("flight") or {}).get("on")),
                alerts=alert_count(ctx), zone=zone, time=now, temp=temp_chip(st),
                infield=bool(inf.get("on", True)) if inf.get("offered") else None)
    if ctx.armed == "flight":
        on = bool((st.get("flight") or {}).get("on"))
        c.rect(150, 6, 330, 30, "amber", r=11)
        c.text(240, 11, f"Tap again: flight {'OFF' if on else 'ON'}", 11.5, "Bold", fill="dark", anchor="ma")
    elif ctx.armed == "infield":
        on = bool((st.get("infield") or {}).get("on", True))
        c.rect(150, 6, 330, 30, "amber", r=11)
        c.text(240, 11, "Tap again: TEST BED" if on else "Tap again: IN FIELD", 11.5, "Bold",
               fill="dark", anchor="ma")
    return c


def vault_bar(c, st, y, after=0, colour=None):
    v = st.get("vault")
    if not v:
        c.text(20, y, "No vault connected", 11, "SemiBold", fill="muted")
        return
    size = v.get("size") or 1
    free = max(0, v.get("free", 0) - after)
    used = 100 * (1 - free / size)
    label = f"{gb(free)} free of {gb(size)}" if not after else f"{gb(free)} free after this card"
    if not after:
        n = checks.space_forecast(st.get("history") or [], v.get("usable"))
        if n is not None:
            label += f" · ~{n} card{'s' if n != 1 else ''}"
    lev = colour or ("red" if v.get("usable", 0) <= after else "green")
    kit.vault_bar(c, y, used, label, colour=lev)


def eta(run):
    started = run.get("started") or 0
    done = run.get("verified_bytes", 0)
    total = run.get("bytes_to_copy", 0)
    el = time.time() - started
    if not started or done <= 0 or el < 3 or total <= done:
        return None
    left = (total - done) / (done / el)
    return f"{max(1, round(left / 60))} min left" if left >= 60 else f"{max(1, int(left))} s left"


def rate(run, key):
    el = time.time() - (run.get("started") or time.time())
    return run.get(key, 0) / el / 1e6 if el > 1 else 0


def today_totals(st):
    start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    runs = [h for h in (st.get("history") or []) if h.get("at", 0) >= start and h.get("kind") == "backup"]
    return len(runs), sum(h.get("copied") or 0 for h in runs), sum(h.get("bytes") or 0 for h in runs)


# --- S1 home / S2 insert vault ------------------------------------------------------------

def s01_home(ctx):
    st = ctx.status
    c = shell(ctx)
    kit.panes(c)
    if not st.get("vault"):
        kit.title(c, "READY", "Connect the vault", "Plug in the SSD · then insert a card")
    else:
        kit.title(c, "READY", "Insert a card", "Any slot · backup starts by itself")
    n, files, by = today_totals(st)
    kit.stat_grid(c, 122, [(str(n), "cards today"), (count(files), "files"), (gb(by) if by else "0 GB", "verified")])
    vault_bar(c, st, 170)
    y = 205
    vc = (st.get("vault_check") or {})
    last = vc.get("last")
    bg = ctx.background()
    if bg:
        kit.info_line(c, y, bg[0], bg[1], bg[2])
        y += 22
    elif vc.get("running"):
        kit.info_line(c, y, "sync", "Vault check running · low priority", "blue")
        y += 22
    if last and not vc.get("running"):
        bad = len(last.get("damaged") or [])
        txt = f"Vault check {hm(last.get('started'))} · " + (
            f"{bad} damaged" if bad else f"{count(last.get('ok', 0))} files OK")
        kit.info_line(c, y, "error" if bad else "check", txt, "red" if bad else "green")
        y += 22
    hist = [h for h in (st.get("history") or []) if h.get("kind") == "backup"]
    if hist:
        h = hist[0]
        res = h.get("result")
        kit.info_line(c, y, "card", f"Last card · {h.get('label')} · {hm(h.get('at'))} · {res}",
                      "blue" if res == "verified" else "red")
        y += 22
    health = st.get("health") or {}
    bad = [k for k, v in health.items() if v.get("state") in ("FAILED", "DEGRADED")]
    if bad:
        kit.info_line(c, y, "warning", f"Health: {', '.join(bad)} not OK · see Alerts", "amber")
        y += 22
    for line in ctx.app_status_lines():
        if y > 290:
            break
        kit.info_line(c, y, line.get("icon", "info"), line["text"], line.get("colour", "muted"))
        y += 22
    if st.get("vault"):
        c.icon(CX, 62, "card", 40, fill="line", anchor="ma")
        c.text(CX, 116, "Nothing to do", 12, "SemiBold", fill="muted", anchor="ma")
        c.text(CX, 134, "Insert a card", 11, fill="muted", anchor="ma")
    else:
        c.icon(CX, 62, "vault", 40, fill="line", anchor="ma")
        c.text(CX, 116, "No vault", 12, "SemiBold", fill="muted", anchor="ma")
    kit.nav(c, "Home", armed=ctx.armed)
    return c


def s02_insert_vault(ctx, card):
    c = shell(ctx)
    kit.panes(c)
    kit.title(c, "CARD WAITING", "Connect the vault", f"{card.get('label')} · {short_id(card.get('card_id'))}")
    c.rect(16, 124, SPLIT - 10, 188, "blue_bg", r=12)
    c.icon(26, 134, "vault", 20, fill="blue")
    c.text(54, 134, "Backup starts by itself", 12.5, "SemiBold")
    c.text(54, 156, "as soon as the vault is connected", 11, fill="muted")
    c.text(20, 210, "Nothing has been read or written yet", 11, fill="muted")
    c.icon(CX, 62, "vault", 40, fill="blue", anchor="ma")
    c.text(CX, 116, "Plug in", 13, "Bold", anchor="ma")
    c.text(CX, 134, "the vault", 13, "Bold", anchor="ma")
    kit.nav(c, "Home", armed=ctx.armed)
    return c


# --- S3 question ---------------------------------------------------------------------------

def _indicator(ind):
    if isinstance(ind, dict):
        (k, v), = ind.items()
        return k, v
    return ind, None


def s03_question(ctx, q):
    st = ctx.status
    c = shell(ctx)
    kit.panes(c)
    kit.title(c, "NEW DISK", q.get("label") or "Untitled disk", f"{gb(q.get('size'))} disk · {q.get('dev')}")
    k, v = _indicator(q.get("indicator"))
    kit.stat_grid(c, 122, [(gb(q.get("size")), "size"), (gb(q.get("camera_bytes")), "camera files"),
                           ("Vault" if q.get("suggest") == "Vault" else "Card", "suggested")])
    warn = {
        "LooksLikeCameraCard": ("amber", "Looks like a camera card", "Choosing Vault will write to it"),
        "ManyCameraFiles": ("blue", "Many camera files", "More than a card holds: copied photos?"),
        "SmallDisk": ("blue", "Small disk", "512 GB or smaller: usually a card"),
        "Empty": ("blue", "Empty disk", "Good for a new vault"),
        "HasFiles": ("blue", "Disk has files", f"{gb(v)} of files on it" if v else ""),
    }.get(k)
    if warn:
        wc, a, b = warn
        c.rect(16, 172, SPLIT - 10, 230, f"{wc}_bg", r=12)
        c.icon(26, 180, "warning" if wc == "amber" else "info", 18, fill=wc)
        c.text(52, 180, a, 12.5, "SemiBold", fill=wc)
        c.text(52, 200, b, 11, fill="amber_soft" if wc == "amber" else "muted")
    more = len(st.get("questions") or []) - 1
    msg = "No vault connected · the core is waiting for you" if not st.get("vault") else "Waiting for your answer"
    c.text(20, 252, msg, 11, fill="muted")
    if more > 0:
        c.text(20, 270, f"+{more} more disk(s) to answer next", 11, fill="muted")
    c.text(RX0 + 12, 50, "What is it?", 12, "SemiBold", fill="muted")
    sug = q.get("suggest")
    armed = ctx.armed == f"vault:{q['id']}"
    kit.button(c, 70, 132, "card", "Camera card", "Back it up · tap",
               fill="sel" if sug == "CameraCard" else "btn",
               subcol=(220, 232, 255) if sug == "CameraCard" else "muted",
               action=("answer", q["id"], "camera"))
    kit.button(c, 140, 202, "vault", "Tap again" if armed else "Vault",
               "Writes · double-tap" if not armed else "Writes to this disk",
               fill="amber" if armed else ("sel" if sug == "Vault" else "btn"),
               fg="dark" if armed else "text", subcol="dark" if armed else "muted",
               action=("arm", f"vault:{q['id']}"))
    kit.nav(c, "Home", armed=ctx.armed)
    return c


# --- S4 copying / S5 card done / S6 re-verify --------------------------------------------

def owner_picker(ctx, c, session, y0=50):
    st = ctx.status
    users = st.get("users") or []
    c.text(RX0 + 12, y0, "Whose photos?", 12, "SemiBold", fill="muted")
    thumbs = ctx.session_thumbs(session, 3) if session else []
    tw = (RX1 - RX0 - 16 - 2 * 6) // 3
    for i, im in enumerate(thumbs):
        c.paste(im, RX0 + 8 + i * (tw + 6), y0 + 20, tw, 34, r=6)
    owner = ctx.owner_of(session)
    y = y0 + 62 if thumbs else y0 + 22
    # Up to 2 users: full-width rows. More: two columns, rows shrink to fit above the nav.
    users = users[:6]
    cols = 1 if len(users) <= 2 else 2
    rows = (len(users) + cols - 1) // cols
    gap = 6
    room = kit.NAV_Y0 - 6 - y
    h = min(40, (room - gap * (rows - 1)) // max(rows, 1))
    w = (RX1 - RX0 - 12 - gap * (cols - 1)) / cols
    size = 14 if cols == 1 else 12
    for i, name in enumerate(users):
        x0 = RX0 + 6 + (i % cols) * (w + gap)
        ry = y + (i // cols) * (h + gap)
        sel = name == owner
        c.rect(x0, ry, x0 + w, ry + h, "sel" if sel else "btn", r=10, outline=None if sel else "btn_line")
        fg = "dark" if sel else "text"
        if cols == 1:
            c.icon(x0 + 12, ry + (h - 20) / 2, "check" if sel else "person", 20, fill=fg)
            c.text(x0 + 38, ry + (h - 17) / 2, name, size, "SemiBold", fill=fg, max_w=w - 46)
        else:
            c.text(x0 + w / 2, ry + (h - 15) / 2, name, size, "SemiBold", fill=fg, max_w=w - 10, anchor="ma")
        if session:
            c.tap(x0, ry, x0 + w, ry + h, ("owner", session, name))
    y += rows * (h + gap)
    return y


def s04_copying(ctx, run):
    st = ctx.status
    c = shell(ctx)
    kit.panes(c)
    kit.card_header(c, 50, run.get("label"), short_id(run.get("card_id")))
    c.text(20, 72, "Copying", 22, "Bold", fill="blue")
    e = eta(run)
    if e:
        c.text(SPLIT - 14, 80, e, 12, "SemiBold", fill="muted", anchor="ra")
    total = run.get("bytes_to_copy") or 0
    rd, vb = run.get("read_bytes", 0), run.get("verified_bytes", 0)
    pct = lambda n: 100 * n / total if total else 0  # noqa: E731
    usb = run.get("card_usb_mbps")
    slow = " · USB 2!" if usb and usb < 1000 else ""
    kit.bar_row(c, 110, "Copy  · card read", pct(rd), f"{gb(rd)} / {gb(total)} · {rate(run, 'read_bytes'):.0f} MB/s{slow}")
    kit.bar_row(c, 160, "Proof · vault read-back", pct(vb), f"{gb(vb)} / {gb(total)} · file by file", colour="green")
    waiting = len(st.get("queue") or [])
    kit.stat_grid(c, 214, [(f"{run.get('verified_files', 0)}/{run.get('to_copy', 0)}", "files"),
                           (str(len(run.get("failed") or [])), "errors"), (f"+{waiting}" if waiting else "0", "waiting")])
    vault_bar(c, st, 262, after=max(0, total - vb))
    owner_picker(ctx, c, run.get("session"))
    kit.nav(c, locked=True, armed=ctx.armed)
    return c


def s05_card_done(ctx, run):
    st = ctx.status
    c = shell(ctx)
    kit.panes(c, bg="amber_bg", left="amber_pane", right="amber_pane")
    kit.card_header(c, 50, run.get("label"), short_id(run.get("card_id")), colour="amber")
    c.text(20, 72, "Card done", 22, "Bold", fill="amber")
    c.text(20, 100, "Proving the last copies · don't format yet", 11, fill="amber_soft")
    total = run.get("bytes_to_copy") or 0
    vb = run.get("verified_bytes", 0)
    kit.bar_row(c, 124, "Copy  · card read", 100, f"{gb(total)} / {gb(total)} · done", colour="amber", muted="amber_soft")
    e = eta(run) or ""
    kit.bar_row(c, 174, "Proof · vault read-back", 100 * vb / total if total else 100,
                f"{gb(vb)} / {gb(total)} · {e}", colour="green", muted="amber_soft")
    waiting = len(st.get("queue") or [])
    kit.stat_grid(c, 228, [(f"{run.get('verified_files', 0)}/{run.get('to_copy', 0)}", "proven"),
                           (str(len(run.get("failed") or [])), "errors"), (f"+{waiting}" if waiting else "0", "waiting")],
                  key_col="amber_soft")
    if ctx.owner_of(run.get("session")) is None and (st.get("users") or []) and run.get("session"):
        owner_picker(ctx, c, run.get("session"))
    else:
        c.icon(CX, 60, "eject", 44, fill="amber", anchor="ma")
        c.text(CX, 116, "Remove", 16, "Bold", anchor="ma")
        c.text(CX, 138, "the card now", 16, "Bold", anchor="ma")
        c.text(CX, 166, "Give it back to the camera", 10.5, fill="amber_soft", anchor="ma")
    kit.nav(c, locked=True, armed=ctx.armed)
    return c


def s06_reverify(ctx, run):
    c = shell(ctx)
    kit.panes(c)
    kit.card_header(c, 50, run.get("label"), short_id(run.get("card_id")))
    c.text(20, 72, "Re-verifying", 22, "Bold", fill="blue")
    e = eta(run)
    if e:
        c.text(SPLIT - 14, 80, e, 12, "SemiBold", fill="muted", anchor="ra")
    total = run.get("bytes_to_copy") or 0
    rd, vb = run.get("read_bytes", 0), run.get("verified_bytes", 0)
    kit.bar_row(c, 110, "Card read", 100 * rd / total if total else 0, f"{gb(rd)} / {gb(total)}")
    kit.bar_row(c, 160, "Vault read", 100 * vb / total if total else 0, f"{gb(vb)} / {gb(total)}", colour="green")
    kit.stat_grid(c, 214, [(f"{run.get('verified_files', 0)}/{run.get('to_copy', 0)}", "checked"),
                           (str(run.get("skipped", 0)), "new on card"), ("0", "written")])
    c.text(20, 262, "Nothing is written · card stays read-only", 11, fill="muted")
    c.icon(CX, 62, "replay", 40, fill="blue", anchor="ma")
    c.text(CX, 116, "Comparing card", 12, "SemiBold", anchor="ma")
    c.text(CX, 134, "and vault again", 12, "SemiBold", anchor="ma")
    c.text(CX, 160, "Stop: Power", 10.5, fill="muted", anchor="ma")
    kit.nav(c, locked=True, armed=ctx.armed)
    return c


# --- S7 / S8 / S9 verdicts ---------------------------------------------------------------

def card_in(st, card_id):
    return any(c.get("card_id") == card_id for c in (st.get("cards") or []))


def reverify_button(ctx, c, last, y):
    if card_in(ctx.status, last.get("card_id")) and not ctx.status.get("run"):
        kit.button(c, y, y + 34, "replay", "Re-verify card", action=("reverify",))


def s07_verified(ctx, last):
    st = ctx.status
    o = last.get("outcome") or {}
    rv = last.get("reverify")
    c = shell(ctx)
    kit.panes(c, bg="green_bg", left="green_pane", right="green_pane")
    kit.card_header(c, 50, last.get("label"), short_id(last.get("card_id")), colour="text")
    c.icon(20, 72, "check", 26, fill="text")
    empty = not rv and (o.get("files_on_card") == 0)
    c.text(52, 72, "Re-verified" if rv else ("Card is empty" if empty else "Verified"), 22, "Bold")
    c.text(20, 104, "Nothing on it to back up" if empty else "SAFE TO FORMAT", 15, "Bold", fill="text")
    if rv:
        rows = [("Checked", f"{rv.get('checked')} files · {gb(rv.get('bytes'))}"),
                ("Matched", f"{rv.get('matched')} card = vault = record"),
                ("Card", f"{len(rv.get('card_differs') or [])} read differently" if rv.get("card_differs") else "OK"),
                ("Errors", "0")]
    else:
        session = o.get("session")
        owner = ctx.owner_of(session) if session else None
        rows = [("Card", f"{count(o.get('files_on_card', 0))} files · {gb(o.get('bytes_on_card', 0))}"),
                ("Vault", f"{count(o.get('copied', 0))} new, {count(o.get('already_verified', 0))} already proven"),
                ("Errors", "0"),
                ("Owner", owner or ("Unassigned" if session else "no new photos"))]
    for i, (k, v) in enumerate(rows):
        y = 134 + i * 22
        c.text(20, y, k, 11.5, fill="green_soft")
        c.text(84, y, v, 12.5, "SemiBold", max_w=SPLIT - 100)
    vault_bar(c, st, 254)
    session = o.get("session")
    if session and ctx.owner_of(session) is None and st.get("users"):
        owner_picker(ctx, c, session)
    else:
        thumbs = ctx.session_thumbs(session, 4) if session else []
        tw, th = 78, 52
        for i, im in enumerate(thumbs):
            c.paste(im, RX0 + 8 + (i % 2) * (tw + 6), 50 + (i // 2) * (th + 6), tw, th, r=8)
        if thumbs:
            c.text(CX, 170, "from the vault copy", 10, fill="green_soft", anchor="ma")
        reverify_button(ctx, c, last, 172 if not thumbs else 176)
    kit.nav(c, "Home", armed=ctx.armed)
    return c


def s08_failed(ctx, last):
    o = last.get("outcome") or {}
    rv = last.get("reverify") or {}
    c = shell(ctx)
    kit.panes(c, bg="red_bg", left="red_pane", right="red_pane")
    kit.card_header(c, 50, last.get("label"), short_id(last.get("card_id")), colour="text")
    c.icon(20, 72, "error", 26, fill="text")
    c.text(52, 72, "Re-verify failed" if rv else "Failed", 22, "Bold")
    c.text(20, 104, "DO NOT FORMAT", 15, "Bold", fill="text")
    if rv:
        names = (rv.get("vault_differs") or []) + (rv.get("both_differ") or []) + \
                (rv.get("unreadable") or []) + (rv.get("vault_missing") or [])
        why = "vault copy damaged or missing" if rv.get("vault_differs") or rv.get("vault_missing") else "differs from the record"
    else:
        names = [f.get("card_path") for f in (o.get("failed") or [])]
        why = (o.get("failed") or [{}])[0].get("reason", "") if o.get("failed") else (last.get("refused") or "")
        if not names and o.get("recon_left"):
            why = f"{o.get('recon_left')} file(s) still on the recon list"
    c.text(20, 132, f"{len(names)} file(s): {why}" if names else why, 11, fill="red_soft", max_w=SPLIT - 34)
    for i, f in enumerate(names[:2]):
        y = 154 + i * 26
        c.rect(16, y, SPLIT - 10, y + 22, "red_row", r=8)
        c.text(26, y + 4, f, 11.5, "Bold", max_w=SPLIT - 46)
    if len(names) > 2:
        c.text(20, 206, f"+{len(names) - 2} more · see Alerts / health page", 10.5, fill="red_soft")
    if rv:
        kit.stat_grid(c, 220, [(str(rv.get("matched", 0)), "matched"), (str(len(names)), "bad"),
                               (str(rv.get("new_on_card", 0)), "new on card")], key_col="red_soft")
    else:
        kit.stat_grid(c, 220, [(count(o.get("copied", 0) + o.get("already_verified", 0)), "verified"),
                               (str(o.get("recon_left", 0)), "on recon list"),
                               ("yes" if o.get("card_removed") else "no", "card pulled")], key_col="red_soft")
    c.icon(RX0 + 14, 54, "replay", 22)
    c.text(RX0 + 14, 86, "Re-insert the", 13, "Bold")
    c.text(RX0 + 14, 104, "card to retry", 13, "Bold")
    for i, t in enumerate(["Failed files are retried", "first. Card stays", "'Do not format'."]):
        c.text(RX0 + 14, 128 + i * 16, t, 10.5, fill="red_soft")
    reverify_button(ctx, c, last, 174)
    kit.nav(c, "Home", armed=ctx.armed)
    return c


def s09_vault_full(ctx, last):
    st = ctx.status
    import re
    m = re.search(r"needs (\d+) bytes, has (\d+)", last.get("refused") or "")
    nb, hb = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    needs, has = (gb(nb), gb(hb)) if m else ("?", "?")
    c = shell(ctx)
    kit.panes(c, bg="red_bg", left="red_pane", right="red_pane")
    kit.card_header(c, 50, last.get("label"), short_id(last.get("card_id")), colour="text")
    c.icon(20, 72, "vault", 26, fill="text")
    c.text(52, 72, "Vault full", 22, "Bold")
    c.text(20, 104, "NOTHING WRITTEN", 15, "Bold", fill="text")
    reserve = (st.get("settings") or {}).get("vault_reserve_gb", 10)
    kit.stat_grid(c, 134, [(needs, "card needs"), (has, "vault has"), (f"{reserve} GB", "kept free")], key_col="red_soft")
    vault_bar(c, st, 190, colour="red")
    c.text(20, 236, "The card is untouched. Keep it", 11, fill="red_soft")
    c.text(20, 252, "unformatted until it's backed up.", 11, fill="red_soft")
    c.icon(RX0 + 14, 54, "vault", 22)
    c.text(RX0 + 14, 86, "Swap in a", 13, "Bold")
    c.text(RX0 + 14, 104, "vault with", 13, "Bold")
    c.text(RX0 + 14, 122, f"{gb(nb - hb)} more" if m else "more space", 13, "Bold")
    c.text(RX0 + 14, 142, "Backup restarts by itself", 10.5, fill="red_soft")
    eject_button(ctx, c, 160, 206)
    kit.nav(c, "Home", armed=ctx.armed)
    return c


def eject_button(ctx, c, y0, y1):
    """Close the vault so it can be unplugged (double tap). Only with a vault in and no backup running."""
    st = ctx.status
    ok = bool(st.get("vault")) and not st.get("run")
    armed = ctx.armed == "eject"
    kit.button(c, y0, y1, "eject", "Tap again" if armed else "Eject vault",
               ("To swap it · tap twice" if ok else "Not while copying") if y1 - y0 >= 46 else None,
               fill="amber" if armed else "btn", action=("arm", "eject") if ok else None)


def s_vault_out(ctx, st):
    """Vault closed with Eject and still plugged in."""
    c = shell(ctx)
    kit.panes(c)
    c.icon(20, 56, "eject", 26, fill="green")
    c.text(52, 56, "Vault closed", 22, "Bold")
    c.text(20, 90, "SAFE TO UNPLUG", 15, "Bold", fill="green")
    c.text(20, 122, f"Unplug {st.get('vault_ejected')},", 13, max_w=SPLIT - 34)
    c.text(20, 142, "then plug in the next vault.", 13, max_w=SPLIT - 34)
    waiting = [x for x in st.get("cards") or [] if x.get("state") == "waiting_for_vault"]
    if waiting:
        n = len(waiting)
        c.text(20, 178, f"{n} card{'s' if n != 1 else ''} waiting: backed up as soon", 11.5, fill="muted")
        c.text(20, 196, "as the next vault is in.", 11.5, fill="muted")
    c.text(20, 236, "A disk used as a vault before is taken", 11, fill="muted")
    c.text(20, 252, "back as it is; a new one is asked about.", 11, fill="muted")
    c.icon(CX, 70, "vault", 40, fill="muted", anchor="ma")
    c.text(CX, 124, "Next vault", 14, "Bold", anchor="ma")
    c.text(CX, 146, "goes here", 14, "Bold", anchor="ma")
    kit.nav(c, "Home", armed=ctx.armed)
    return c


def s_note(ctx, last):
    """A finished run with no verdict (re-verify with new files, or incomplete)."""
    c = shell(ctx)
    kit.panes(c, bg="amber_bg", left="amber_pane", right="amber_pane")
    kit.card_header(c, 50, last.get("label"), short_id(last.get("card_id")), colour="text")
    c.icon(20, 72, "warning", 26, fill="text")
    c.text(52, 72, "Not finished", 22, "Bold")
    c.text(20, 104, "NOT YET SAFE TO FORMAT", 15, "Bold", fill="text")
    c.text(20, 134, last.get("refused") or "", 11.5, fill="amber_soft", max_w=SPLIT - 34)
    c.text(RX0 + 14, 60, "Re-insert the card", 12, "Bold")
    c.text(RX0 + 14, 78, "to run a backup", 12, "Bold")
    kit.nav(c, "Home", armed=ctx.armed)
    return c


def verdict(ctx, last):
    if last.get("refused") and "vault full" in last["refused"].lower():
        return s09_vault_full(ctx, last)
    if last.get("verdict") == "Green":
        return s07_verified(ctx, last)
    if last.get("verdict") == "Red":
        return s08_failed(ctx, last)
    return s_note(ctx, last)


# --- S15 shutdown --------------------------------------------------------------------------

def s15_shutdown(ctx, closed=None):
    c = Canvas()
    c.icon(W / 2, 80, "power", 56, fill="muted", anchor="ma")
    c.text(W / 2, 160, "Shutting down", 22, "Bold", anchor="ma")
    if closed is True:
        c.text(W / 2, 194, "Vault closed safely", 13, fill="green", anchor="ma")
    elif closed is False:
        c.text(W / 2, 194, "Vault set read-only (flushed)", 13, fill="amber", anchor="ma")
    else:
        c.text(W / 2, 194, "Closing the vault…", 13, fill="muted", anchor="ma")
    c.text(W / 2, 230, "Safe to unplug when the screen goes dark", 13, fill="muted", anchor="ma")
    return c


def no_core(ctx):
    """The core isn't answering: say so plainly (backups need the core)."""
    c = Canvas()
    zone, now = ctx.clock()
    c.text(W - 10, 11, now, 14, "SemiBold", anchor="ra")
    c.icon(W / 2, 70, "sync", 48, fill="amber", anchor="ma")
    c.text(W / 2, 140, "Starting…", 22, "Bold", anchor="ma")
    c.text(W / 2, 176, "Waiting for the backup service", 13, fill="muted", anchor="ma")
    c.text(W / 2, 200, "If this stays, restart the rig", 12, fill="muted", anchor="ma")
    return c


def busy_lock_overlay(c):
    """Nothing to draw: the nav already shows the lock."""
    return c


__all__ = ["s01_home", "s02_insert_vault", "s03_question", "s04_copying", "s05_card_done", "s06_reverify",
           "s07_verified", "s08_failed", "s09_vault_full", "verdict", "s15_shutdown", "no_core", "H",
           "eject_button", "s_vault_out"]
