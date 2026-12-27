"""HackRow Discord helper. Run it every 10 minutes. Standard library only, no state kept.
It uses plain REST calls, so it can share a token with a bot that is already online.
Token: environment variable HACKROW_DISCORD_TOKEN. Options: --loop (keep running, once every 10 minutes), --dry-run (change nothing), --now 2026-12-27T18:05"""
import json, os, re, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
IST = timezone(timedelta(hours=5, minutes=30))
GUILD, BOT = "1580060828013568025", "1580568922648739853"
CHAIR = os.environ.get("HACKROW_CHAIR_ID", "1488485717792395366")  # Rishabh's Discord user id: only his word approves a mail
CH = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "discord_manifest.json")))
TEAMS = {"Technology": ("tech", "1580062517282078760"), "Design": ("design", "1580062264252301523"), "Marketing": ("marketing", "1580062720248778772"),
         "Finance": ("finance", "1580062683015680030"), "Programs": ("programs", "1580062800716497066"), "Partnerships": ("partnerships", "1580062610806542376")}
STATUS = ["To do", "In progress", "Ready to check", "Stuck", "Done"]

# ---------- rules (no network, tested in test_worker.py) ----------
def word(m, *ws): return re.match(r"\W*(" + "|".join(ws) + r")\b", m["content"], re.I) is not None
def human(m): return not m["author"].get("bot") and m.get("type", 0) in (0, 19)
def has_file(m): return bool(m.get("attachments")) or "http" in m["content"]

def task_status(msgs, current):
    """msgs oldest first, without the task text. Only replies after the bot's last message count, so a review isn't undone."""
    last = max([i for i, m in enumerate(msgs) if m["author"]["id"] == BOT], default=-1)
    new = current
    for m in msgs[last + 1:]:
        if not human(m): continue
        if m["author"]["id"] == CHAIR and word(m, "done", "approved"): new = "Done"
        elif word(m, "stuck", "blocked"): new = "Stuck"
        elif new != "Done" and (has_file(m) or word(m, "done", "finished", "complete", "completed")): new = "Ready to check"
        elif new != "Done" and word(m, "started", "starting"): new = "In progress"
    return new

def mail_status(starter, msgs, current):
    """Returns (tag, note). Approved needs Rishabh's own reply, given after the text was last edited."""
    dec = None
    for m in msgs:
        if m["author"]["id"] == CHAIR:
            if word(m, "approved", "approve"): dec = ("Approved", m["timestamp"])
            elif word(m, "change", "changes"): dec = ("Changes needed", m["timestamp"])
    ed = starter.get("edited_timestamp")
    if dec and dec[0] == "Approved" and ed and ed > dec[1]:
        return "Waiting", "The mail was edited after it was approved, so it needs a new yes from Rishabh before it's sent."
    if not dec:
        if current in ("Approved", "Sent", "Replied"):
            return "Waiting", "This mail doesn't have Rishabh's approval yet. Please don't send it until he replies \"approved\" here."
        return current or "Waiting", None
    if dec[0] == "Changes needed": return "Changes needed", None
    if current in ("Sent", "Replied"): return current, None
    if any(human(m) and m["timestamp"] > dec[1] and word(m, "sent") for m in msgs): return "Sent", None
    return "Approved", None

def request_status(msgs, current):
    new = current or "Open"
    for m in msgs:
        if human(m) and word(m, "accepted", "accept"): new = "Accepted" if new == "Open" else new
        if human(m) and word(m, "finished"): new = "Finished"
    return new

def due(text, now):
    m = re.search(r"\*\*Due:\*\* (.+)", text)
    if not m: return None
    d = re.search(r"(\d{1,2}) ([A-Z][a-z]{2})", m[1]); t = re.search(r"(\d{1,2})(?::(\d\d))? ?(am|pm)", m[1])
    if not d: return None
    h = (int(t[1]) % 12 + (12 if t[3] == "pm" else 0)) if t else 23
    dates = []  # no year is written, so take the one that puts the date closest to today
    for year in (now.year - 1, now.year, now.year + 1):
        try: dates.append(datetime.strptime(f"{d[1]} {d[2]} {year}", "%d %b %Y"))
        except ValueError: pass  # 29 Feb outside a leap year
    if not dates: return None
    best = min(dates, key=lambda x: abs((x.date() - now.date()).days))
    return best.replace(hour=h, minute=int(t[2] or 0) if t else 59, tzinfo=IST)

def clock(d): return d.strftime("%I:%M %p").lstrip("0").replace(":00", "").lower()
def link(t): return f"https://discord.com/channels/{GUILD}/{t['id']}"

def reminder(team, tasks, now):
    open_ = sorted((t for t in tasks if t["team"] == team and t["due"] and t["due"].date() <= now.date() and t["status"] in ("To do", "In progress", "Stuck")), key=lambda t: t["due"])
    if not open_: return None
    lines = [f"<@&{TEAMS[team][1]}> **Still open today, {now.day} {now:%b}**"]
    for t in open_:
        when = "due " + clock(t["due"]) if t["due"].date() == now.date() else f"was due {t['due'].day} {t['due']:%b}"
        lines.append(f"- [{t['title']}](<{link(t)}>), {when}" + (", stuck" if t["status"] == "Stuck" else ""))
    lines.append("Reply in the task with the file or link when it's finished, or \"stuck\" and why.")
    return "\n".join(lines)

def summary(tasks, now):
    out = [f"**Team tasks, {now.day} {now:%b}**"]
    for team in TEAMS:
        ts = [t for t in tasks if t["team"] == team and t["due"] and t["due"].date() <= now.date()]
        if ts: out.append(f"- {team}: " + ", ".join(f"{sum(t['status'] == s for t in ts)} {s.lower()}" for s in STATUS if any(t["status"] == s for t in ts)))
    return "\n".join(out) if len(out) > 1 else None

# ---------- Discord ----------
DRY = "--dry-run" in sys.argv
def api(method, path, body=None):
    if DRY and method != "GET":
        print("would", method, path, json.dumps(body, ensure_ascii=False)[:1500]); return {}
    for _ in range(6):
        r = urllib.request.Request("https://discord.com/api/v10" + path, method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": "Bot " + os.environ["HACKROW_DISCORD_TOKEN"], "User-Agent": "DiscordBot (https://hackrow.club, 1.0)", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=20) as f:
                x = f.read(); return json.loads(x) if x else {}
        except urllib.error.HTTPError as e:
            x = e.read().decode()
            if e.code == 429: time.sleep(json.loads(x).get("retry_after", 1) + .2); continue
            raise RuntimeError(f"Discord said {e.code} for {method} {path}: {x[:200]}")
    raise RuntimeError("Discord kept rate limiting " + path)

def split(text, n=1900):
    out = [""]
    for l in text.split("\n"):
        if len(out[-1]) + len(l) + 1 > n: out.append("")
        out[-1] += l + "\n"
    return [x.strip() for x in out if x.strip()]

def say(ch, text, roles=()):
    for p in split(text): api("POST", f"/channels/{ch}/messages", {"content": p, "allowed_mentions": {"parse": [], "roles": list(roles)}})

def said_today(ch, start, now):
    return any(m["author"]["id"] == BOT and start in m["content"] and datetime.fromisoformat(m["timestamp"]).astimezone(IST).date() == now.date()
               for m in api("GET", f"/channels/{ch}/messages?limit=50"))

def main():
    now = datetime.now(IST)
    if "--now" in sys.argv: now = datetime.fromisoformat(sys.argv[sys.argv.index("--now") + 1]).replace(tzinfo=IST)
    if not CHAIR: raise SystemExit("HACKROW_CHAIR_ID is not set")
    active = api("GET", f"/guilds/{GUILD}/threads/active")["threads"]; tasks = []
    for key in ("tasks", "ptasks", "requests", "mail"):
        ids = {t["id"]: t["name"] for t in api("GET", f"/channels/{CH[key]}")["available_tags"]}; by = {v: k for k, v in ids.items()}
        for th in (t for t in active if t["parent_id"] == CH[key]):
            names = [ids[i] for i in th.get("applied_tags", []) if i in ids]
            allm = api("GET", f"/channels/{th['id']}/messages?limit=100")[::-1]
            st = next((m for m in allm if m["id"] == th["id"]), None) or api("GET", f"/channels/{th['id']}/messages/{th['id']}")
            msgs = [m for m in allm if m["id"] != th["id"]]
            kinds = STATUS if key in ("tasks", "ptasks") else ["Open", "Accepted", "Finished"] if key == "requests" else ["Waiting", "Changes needed", "Approved", "Sent", "Replied"]
            cur = next((n for n in names if n in kinds), None); note = None
            if key == "mail": new, note = mail_status(st, msgs, cur)
            elif key == "requests": new = request_status(msgs, cur)
            else: new = task_status(msgs, cur or "To do")
            if new != cur:
                api("PATCH", f"/channels/{th['id']}", {"applied_tags": ([by[new]] + [by[n] for n in names if n not in kinds])[:5]})
                print(key, th["name"], cur, "->", new)
                if note: say(th["id"], note)
            if kinds is STATUS:
                tasks.append({"id": th["id"], "title": th["name"], "status": new, "due": due(st["content"], now),
                              "team": "Partnerships" if key == "ptasks" else next((n for n in names if n in TEAMS), None)})
    if 18 <= now.hour < 20:
        for team, (key, role) in TEAMS.items():
            text = reminder(team, tasks, now)
            if text and not said_today(CH[key], "Still open today", now): say(CH[key], text, [role])
    if 21 <= now.hour < 23 and not said_today(CH["updates"], "Day-end update", now):
        say(CH["updates"], f"**Day-end update, {now.day} {now:%b}**\nOne reply from each team: done (with links), next, stuck.")
    if now.hour == 23:
        text = summary(tasks, now)
        if text and not said_today(CH["updates"], "Team tasks,", now): say(CH["updates"], text)
    print("checked", len(tasks), "tasks at", now.strftime("%d %b %H:%M"))
def loop():
    while True:
        try: main()
        except Exception as e: print("run failed:", type(e).__name__, str(e)[:300], flush=True)
        sys.stdout.flush(); time.sleep(600)

if __name__ == "__main__": loop() if "--loop" in sys.argv else main()
