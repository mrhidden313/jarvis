"""Past conversations (Feature 06). Each has a transcript of its own in JARVIS Home/Chats, the way Claude and Antigravity keep theirs: every word
said and every step taken with its result (core.transcript writes it). JARVIS looks things up there by itself: search finds the place, show reads
around it, resume goes on from there. The files are the truth, the user may edit or delete them; the day files from before 16 Dec 2026 are read
as they are. The search index (SQLite FTS5) only saves time: it stays on this PC, follows the files, and is made anew when it is missing."""
import re, sqlite3, threading, time, unicodedata
from contextlib import closing
from . import core

INDEX, VERSION = core.DATA / "chat-index.db", 1
HEAD = re.compile(r"^\*\*(?:(\d{4}-\d\d-\d\d) )?(\d\d:\d\d) (\w+):\*\* ", re.M)
ROOM = 6000  # letters of a transcript that show gives at once
HITS = 8
SMALL = frozenset("""hai hain tha thi the ho hua hui hue ka ki ke ko se mein main me par pe ne aur ya kya kyun kab kahan kaun kis jo jab wo woh ye yeh is us
bhi hi to ab kar karo karna kiya batao bata mera meri mere apna apni aap tum hum mujhe baat baare bare thi koi kuch a an the is was were of for to in on at and
or what when where who did we i you my our about it that this ہے ہیں تھا تھی تھے کا کی کے کو سے میں پر نے اور یا کیا کب کہاں جو وہ یہ بھی ہی تو
है हैं था थी थे का की के को से में पर ने और या क्या कब कहाँ कहां जो वो वह ये यह भी ही तो""".split())
_lock, _heads = threading.Lock(), {}

# Roman Urdu is spelt a dozen ways, and the live ears write the same word in Urdu or Hindi letters: a word is also kept by its sound, the
# consonants that all of these have in common ("Peshawar", "پشاور", "पेशावर" -> "pxr")
SCRIPT = {**dict(zip("بپتٹثجچحخدڈذرڑزژسشصضطظغفقکكگلمنہھ", "bpttsjchkddjrrjjsxsjtjgfkkkglmnh~")),
          **dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमरलशषसह", "kkggnccjjnttddnttddnpfbbmrlxxsh"))}
VOWELS = set("aeiouاآعأإئؤءअआइईउऊएऐओऔऑऍऋ")
GLIDES = {"w": "v", "v": "v", "y": "y", "و": "v", "ی": "y", "ي": "y", "व": "v", "य": "y"}  # consonant in one spelling, vowel in another: only at the start
PAIRS = [(unicodedata.normalize("NFC", a), b) for a, b in (("x", "ks"), ("sh", "x"), ("ch", "c"), ("ph", "f"), ("q", "k"), ("z", "j"), ("ड़", "r"), ("ढ़", "r"), ("ज़", "j"))]


def words(text):
    return re.findall(r"[\w\u0900-\u097f]+", text.lower())


def sound(word):
    """What a word sounds like, as its consonants."""
    word, out = re.sub(r"c(?=[eiy])", "s", unicodedata.normalize("NFC", word)), ""
    word = re.sub(r"[ंँ](?=.)", "न", re.sub(r"c(?!h)", "k", word))  # a nasal dot inside a word is an n, at its end it is hardly heard
    for a, b in PAIRS:
        word = word.replace(a, b)
    for i, ch in enumerate(word):
        if ch in VOWELS:
            out += "" if i else "a"
        elif ch in GLIDES:
            out += "" if i else GLIDES[ch]
        elif (ch := SCRIPT.get(ch, ch if ch.isascii() and ch.isalnum() else "~")) == "h":
            out += "" if i else ch  # "nahi", "nhi"; and the h of kh, th, bh
        elif ch != "~" and out[-1:] != ch:
            out += ch
    return out


# The files

def read(path):
    """[(date and time, speaker, words)] of one transcript, in order."""
    text = path.read_text(encoding="utf-8", errors="replace")
    heads = [*HEAD.finditer(text)]
    ends = [h.start() for h in heads[1:]] + [len(text)]
    return [(f"{h[1] or path.stem[:10]} {h[2]}", h[3], text[h.end():end].strip()) for h, end in zip(heads, ends)]


def _head(path):
    """What one line of a list tells about a conversation; kept until the file changes."""
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    if _heads.get(path.name, (None,))[0] != key:
        said = read(path)
        asked = [text for _, who, text in said if who == "you"]
        title = next((t for t in asked if len(t.split()) > 3), "") or (asked or [said[0][2] if said else ""])[0]
        _heads[path.name] = key, {"id": path.stem, "title": " ".join(core.redact(title, said=True).split())[:80] or "(khali)", "from": said[0][0] if said else path.stem[:10],
                                  "to": said[-1][0] if said else path.stem[:10], "count": sum(who in ("you", "jarvis") for _, who, _ in said)}
    return _heads[path.name][1]


def listing(since="", until=""):
    """The conversations, the latest first. since, until: dates, "2026-12-01"."""
    heads = [_head(p) for p in core.CHATS.glob("*.md")]
    return sorted((h for h in heads if h["to"][:10] >= since and (not until or h["from"][:10] <= until)), key=lambda h: h["to"], reverse=True)


def line(head):
    return f"{head['id']}: {head['from']} to {head['to'][11:] if head['to'][:10] == head['from'][:10] else head['to']}, {head['count']} messages, begins: {head['title']}"


def index(count=5):
    """The latest conversations before this one, a line each, as the brain gets them with every message."""
    return "\n".join(line(h) for h in listing()[:count + 1] if not core.conversation or h["id"] != core.conversation.stem)


def _path(conversation):
    path = core.CHATS / f"{conversation.strip().removesuffix('.md')}.md"
    if path in core.CHATS.glob("*.md"):
        return path
    raise LookupError(f"there is no conversation '{conversation}'. The latest: " + ("; ".join(line(h) for h in listing()[:5]) or "none"))


def moment(when):
    """(transcript, its messages, the place in them) of the first thing said at or after a moment of that day, "2026-12-16 03:59"; None when nothing was."""
    best = None
    for path in core.CHATS.glob("*.md"):
        head = _head(path)
        if head["to"] >= when and head["from"][:10] <= when[:10]:
            said = read(path)
            at = next((i for i, m in enumerate(said) if m[0] >= when), None)
            if at is not None and said[at][0][:10] == when[:10] and (not best or said[at][0] < best[1][best[2]][0]):
                best = path, said, at
    return best


# The index

def _set_up(db):
    if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
        db.executescript(f"""PRAGMA secure_delete = ON;
            DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS said;
            CREATE TABLE files(name TEXT PRIMARY KEY, changed INTEGER, size INTEGER);
            CREATE VIRTUAL TABLE said USING fts5(file UNINDEXED, n UNINDEXED, at UNINDEXED, who UNINDEXED, text UNINDEXED, words, sound,
                tokenize = "unicode61 remove_diacritics 2 categories 'L* N* Co Mn Mc'");
            INSERT INTO said(said, rank) VALUES('secure-delete', 1);
            PRAGMA user_version = {VERSION};""")


def _follow(db):
    """Take in the files that are new, changed or gone since the last time; the rest is left alone."""
    files = {p.name: p for p in core.CHATS.glob("*.md")}
    for name, changed, size in db.execute("SELECT * FROM files").fetchall():
        stat = files[name].stat() if name in files else None
        if stat and (changed, size) == (stat.st_mtime_ns, stat.st_size):
            del files[name]
            continue
        db.execute("DELETE FROM said WHERE file = ?", (name,))
        db.execute("DELETE FROM files WHERE name = ?", (name,))
    for name, path in files.items():
        stat = path.stat()
        for n, (at, who, text) in enumerate(read(path), 1):
            if len(path.stem) == 10:
                text = core.redact(text, said=True)  # the old day files hold what was not yet kept out of them
            found = words(text)
            db.execute("INSERT INTO said VALUES(?, ?, ?, ?, ?, ?, ?)", (name, n, at, who, text, " ".join(found), " ".join(filter(None, map(sound, found)))))
        db.execute("INSERT INTO files VALUES(?, ?, ?)", (name, stat.st_mtime_ns, stat.st_size))
    db.commit()


def _ask(run):
    """run(the index, up to date). A broken index is thrown away and made anew from the files."""
    with _lock:
        for again in (True, False):
            try:
                with closing(sqlite3.connect(INDEX, timeout=10)) as db:
                    _set_up(db)
                    _follow(db)
                    return run(db)
            except sqlite3.DatabaseError:
                if not again:
                    raise
                INDEX.unlink(missing_ok=True)


def _queries(wanted):
    """The search in FTS5's words, the strict one first: every word of one of the wordings ("logo ka rang | logo color"), then any of them."""
    ways = []
    for way in re.split(r"\s*\|\s*", wanted):
        if quoted := re.fullmatch(r'\W*"(.+)"\W*', way):  # the exact words
            ways.append([f'words : "{" ".join(words(quoted[1]))}"'])
            continue
        terms = [w for w in words(way) if w not in SMALL] or words(way)
        ways.append([f'(words : "{w}"*' + (f' OR sound : "{s}")' if len(s := sound(w)) > 1 else ")") for w in terms])
    ways = [w for w in ways if w]
    return [" OR ".join("(" + " AND ".join(w) + ")" for w in ways), " OR ".join(t for w in ways for t in w)] if ways else []


def search(wanted, since="", until="", who="", before=None, count=HITS):
    """The places where this was said, the best first: [{id, n, at, who, text}]. before: (file name, message number): from there on that file is
    left out, for the question itself has the words too."""
    found = {}
    for query in _queries(wanted):
        rows = _ask(lambda db: db.execute(
            # a step or a page that was read counts half: mostly it is the words that are looked for
            "SELECT file, n, at, who, text FROM said WHERE said MATCH ? AND at >= ? AND at <= ? AND (? = '' OR who = ?) AND NOT (file = ? AND n >= ?) "
            "ORDER BY bm25(said, 0, 0, 0, 0, 0, 3.0, 1.0) * (CASE WHEN who IN ('you', 'jarvis') THEN 2 ELSE 1 END), at DESC LIMIT ?",
            (query, since, (until or "9999") + " 99", who, who, *(before or ("", 0)), count)).fetchall())
        for file, n, at, speaker, text in rows:
            found.setdefault((file, n), {"id": file.removesuffix(".md"), "n": n, "at": at, "who": speaker, "text": text})
        if len(found) >= 3:
            break  # the loose search is for when the strict one finds next to nothing
    return [*found.values()][:count]


def excerpt(text, wanted, room=300):
    """The part of a message around the first of the wanted words."""
    text, sounds = " ".join(core.redact(text, said=True).split()), {sound(w) for w in words(wanted) if w not in SMALL}
    at = next((m.start() for m in re.finditer(r"[\w\u0900-\u097f]+", text) if sound(m[0].lower()) in sounds), 0)
    start = max(0, at - room // 3) if len(text) > room else 0
    return ("…" if start else "") + text[start:start + room] + ("…" if len(text) > start + room else "")


# What the brain asks for

def asked():
    """Where the user's latest message stands: (file name, its number); None when nothing is kept of this conversation."""
    if not core.conversation or not core.conversation.exists():
        return None
    said = read(core.conversation)
    return core.conversation.name, next((n for n in range(len(said), 0, -1) if said[n - 1][1] == "you"), len(said) + 1)


def find(wanted, since="", until="", who=""):
    """search, as text for the brain: each hit with what stood beside it."""
    hits = search(wanted, since, until, {"user": "you", "me": "jarvis"}.get(who.lower(), who.lower()), asked())
    if not hits:
        return ""
    out = []
    for i, hit in enumerate(hits):
        out.append(f"- {hit['at']} {hit['who']}: {excerpt(hit['text'], wanted)} (conversation {hit['id']}, message {hit['n']})")
        if i < 3:  # what was answered, or asked: often that is the thing looked for
            said, n = read(core.CHATS / f"{hit['id']}.md"), hit["n"]
            near = next((m for m in (said[n:n + 4] if hit["who"] == "you" else said[max(0, n - 5):n - 1][::-1]) if m[1] == ("jarvis" if hit["who"] == "you" else "you")), None)
            if near and not any(h["at"] == near[0] and h["text"][:60] == near[2][:60] for h in hits):
                out.append(f"    {'then' if hit['who'] == 'you' else 'before it'} {near[1]}: {excerpt(near[2], wanted, 200)}")
    return "\n".join(out)


def show(conversation="", at="", room=ROOM):
    """Read a transcript as it stands. conversation: its name ('' = the one going on); at: a message's number or a time in it; '' = its end."""
    path = _path(conversation) if conversation.strip() else core.conversation
    if not path or not path.exists():
        raise LookupError("nothing is kept of this conversation")
    said, at = read(path), at.strip().lstrip("#")
    if not said:
        raise LookupError("that transcript is empty")
    rows = [f"[{n} · {when} {who}] {core.redact(text, said=True)[:1500]}" for n, (when, who, text) in enumerate(said, 1)]
    if at.isdigit():
        start = min(max(int(at), 1), len(rows)) - 1
    elif m := re.search(r"(?:(\d{4}-\d\d-\d\d)[ T])?(\d\d?:\d\d)", at):
        wanted = f"{m[1] or said[0][0][:10]} {m[2]:0>5}"
        start = next((i for i, s in enumerate(said) if s[0] >= wanted), len(said) - 1)
    else:
        start = len(rows)
    first = last = start  # from the place on, a little before it too; without a place, the end
    if start < len(rows):
        first, used = max(0, start - 3), 0
        while last < len(rows) and used < room:
            used += len(rows[last])
            last += 1
    else:
        used = 0
        while first and used + len(rows[first - 1]) < room:
            first -= 1
            used += len(rows[first])
        first = min(first, len(rows) - 1)
    return (f"Conversation {path.stem}, messages {first + 1} to {last} of {len(rows)}"
            + (f" (open with at = {last + 1} goes on, at = {max(1, first - 15)} goes back)" if first or last < len(rows) else "") + ":\n" + "\n".join(rows[first:last]))


def resume(conversation=""):
    """Go on with an earlier conversation ('' = the last one before this): what is said from now on goes into its transcript. Returns its end."""
    if not conversation.strip():
        conversation = next((h["id"] for h in listing() if not core.conversation or h["id"] != core.conversation.stem), "")
        if not conversation:
            raise LookupError("there is no earlier conversation")
    path, told = _path(conversation), show(conversation)
    # a day file from before has another form: it stays as it is, and the words go into a new transcript
    core.conversation = path if len(path.stem) > 10 else None
    return told


def tail(path, count=8):
    """The last words of a conversation: [(speaker, words, time)]."""
    return [(who, core.redact(text, said=True), at) for at, who, text in read(path) if who in ("you", "jarvis")][-count:]


# The user's own hand: Settings > Baat-cheet

def delete(conversation):
    """Delete a conversation for good, from the index too. Returns the moments something was said in it: what the memory took from there."""
    path = _path(conversation)
    times = {at for at, _, _ in read(path)}
    path.unlink()
    _heads.pop(path.name, None)
    if core.conversation == path:
        core.conversation = None
    _ask(lambda db: None)
    return times


def older(months):
    """The conversations that ended more than so many months ago."""
    limit = time.strftime("%Y-%m-%d", time.localtime(time.time() - int(months) * 30.4 * 86400)) if int(months) else ""
    return [h["id"] for h in listing() if h["to"][:10] < limit]
