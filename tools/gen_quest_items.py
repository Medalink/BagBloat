#!/usr/bin/env python3
# Generates Bag Bloat's QuestItems.lua: itemID -> the quests that hand the item
# out, use it up, drop it or ask for it, plus the quests that can be done more
# than once and the quests only one faction can take. The addon calls an item safe
# to delete only when every quest listed for it is done, so the table is the union
# of every source and no pair is dropped because sources disagree.
#
# Rerun (from the addon repo root; paths are examples):
#   python -I tools/gen_quest_items.py \
#       --classicdb <ClassicDB_1_12_1_z2815.sql.gz from cmangos/classic-db Full_DB/> \
#       --eglink <data/wowf of JIVESCORP/eg-link-output-wowf: build folders, each with
#                 quests.enUS.json, quest_scan.json and item_uses.json> \
#       --eglink <data/wow_classic_beta of the same repository> \
#       --tdb <TDB_full_world_forever_2026_10_14.sql from the Karrz1/ForeverCore
#              release forever-tdb-2026-10-14, extracted from its .7z> \
#       --client <Forever client csv folder with Item, ItemSparse, ChrRaces, QuestV2> \
#       --forever tools/forever_quest_items.csv \
#       --out QuestItems.lua
#
# --classicdb, --eglink and --client are required, --tdb is optional, and --eglink
# repeats, once per EG Link product folder. Add --questcache <Cache/WDB/enUS/questcache.wdb of a Forever client> to
# first add that cache's quest start items to the --forever file. The cache holds
# what the server sent for the quests that client has seen, Forever's own quests
# included. --committed names the table to compare against when it is not the --out
# file (default: the --out file as it stands). --commit, --eg-commit, --tdb-release and --client-build name the sources
# in the output header.
#
# Standard library only, deterministic. The inputs are parsed as data and never
# executed. It exits with an error when the new table has fewer items than the
# committed one or loses a committed pair whose item is still in the client.

import argparse
import collections
import csv
import gzip
import json
import os
import re
import struct
import sys

csv.field_size_limit(1 << 28)

QUEST_ITEM_CLASS = 12
LINE_WIDTH = 100
MIN_ITEMS = 2217
WDB_HEADER_BYTES = 24
WDB_RECORD_SIZE_BYTE = 12
WDB_FOREVER_RECORD_SIZE = 12296
WDB_START_ITEM_BYTE = 96
FOREVER_ITEM_ID_FLOOR = 150000

DEFAULT_CLASSIC_COMMIT = "04bc47631b680b99cdfeee88488dafb5e871c207"
DEFAULT_EG_COMMIT = "58ca87ef508e58bdf2b548f69d5609b75dd4bab7"
DEFAULT_TDB_RELEASE = "forever-tdb-2026-10-14"
DEFAULT_CLIENT_BUILD = "1.60.1.71037"

CLASSIC_QUEST_COLUMNS = {
    "entry": 0, "RequiredRaces": 8, "QuestFlags": 20, "SpecialFlags": 21, "SrcItemId": 27,
    "ReqItemId1": 40, "ReqItemId2": 41, "ReqItemId3": 42, "ReqItemId4": 43,
    "ReqSourceId1": 48, "ReqSourceId2": 49, "ReqSourceId3": 50, "ReqSourceId4": 51,
}
CLASSIC_ITEM_COLUMNS = {"entry": 0, "name": 3}
CLASSIC_QUEST_COLUMN_COUNT = 130
CLASSIC_SRC_ITEM_CORRECTIONS = {9018: 22047}
CLASSIC_ALLIANCE_MASK = 77
CLASSIC_HORDE_MASK = 178
CLASSIC_REPEATABLE_BIT = 1

TDB_QUEST_COLUMNS = {
    "ID": 0, "StartItem": 19, "Flags": 23, "ItemDrop1": 35, "ItemDrop2": 37,
    "ItemDrop3": 39, "ItemDrop4": 41, "AllowableRaces": 106, "ResetByScheduler": 119,
}
TDB_QUEST_COLUMN_COUNT = 122
TDB_OBJECTIVE_COLUMNS = {"QuestID": 1, "Type": 2, "ObjectID": 5}
TDB_OBJECTIVE_COLUMN_COUNT = 15
TDB_ADDON_COLUMNS = {"ID": 0, "SpecialFlags": 17}
TDB_ADDON_COLUMN_COUNT = 19
TDB_OBJECTIVE_TYPE_ITEM = 1
TDB_SPECIAL_REPEATABLE = 0x1
TDB_SPECIAL_MONTHLY = 0x10

FLAG_DAILY = 0x1000
FLAG_WEEKLY = 0x8000

MISSING_DATASET_STUB = "404: Not Found"

SIDE_ALLIANCE, SIDE_HORDE = 1, 2

SOURCES = ("classic", "eg", "client", "cache", "tdb")


def sql_rows(line):
    """Yields each (...) tuple of one INSERT ... VALUES line as a list of strings."""
    i = line.index("VALUES") + len("VALUES")
    n = len(line)
    row, cur, depth = [], [], 0
    while i < n:
        c = line[i]
        if c == "'":
            i += 1
            while i < n:
                c = line[i]
                if c == "\\":
                    cur.append(line[i + 1])
                    i += 2
                    continue
                if c == "'":
                    if i + 1 < n and line[i + 1] == "'":
                        cur.append("'")
                        i += 2
                        continue
                    break
                cur.append(c)
                i += 1
        elif c == "(":
            depth += 1
            row, cur = [], []
        elif c == ")":
            depth -= 1
            row.append("".join(cur).strip())
            yield row
            cur = []
        elif c == "," and depth == 1:
            row.append("".join(cur).strip())
            cur = []
        elif depth == 1:
            cur.append(c)
        i += 1


def read_tables(f, expect):
    """Yields (table, row) for the INSERT rows of the tables in expect.

    expect maps table -> (column count or None, {column name: position}); the
    dump's own CREATE TABLE must put every named column at that position.
    """
    columns = {}
    pending = None
    for line in f:
        if pending is not None:
            if line.startswith(")"):
                table, cols = pending
                count, named = expect[table]
                if count is not None and len(cols) != count:
                    sys.exit("%s has %d columns, expected %d" % (table, len(cols), count))
                for name, pos in named.items():
                    if cols[pos] != name:
                        sys.exit("%s column %d is %r, expected %r" % (table, pos, cols[pos], name))
                columns[table] = len(cols)
                pending = None
                continue
            m = re.match(r"\s*`(\w+)`", line)
            if m:
                pending[1].append(m.group(1))
            continue
        if line.startswith("CREATE TABLE `"):
            table = line[len("CREATE TABLE `"):line.index("`", len("CREATE TABLE `"))]
            if table in expect:
                pending = (table, [])
            continue
        if line.startswith("INSERT INTO `"):
            table = line[len("INSERT INTO `"):line.index("`", len("INSERT INTO `"))]
            if table not in expect:
                continue
            if table not in columns:
                sys.exit("INSERT into %s before its CREATE TABLE" % table)
            for row in sql_rows(line):
                if len(row) != columns[table]:
                    sys.exit("%s row has %d columns, expected %d" % (table, len(row), columns[table]))
                yield table, row
    missing = [t for t in expect if t not in columns]
    if missing:
        sys.exit("no CREATE TABLE for %s" % ", ".join(missing))


def read_client(client_dir):
    item_class, names, start_quest, questv2 = {}, {}, {}, set()
    with open(os.path.join(client_dir, "Item.csv"), newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            item_class[int(row["ID"])] = int(row["ClassID"])
    with open(os.path.join(client_dir, "ItemSparse.csv"), newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            names[int(row["ID"])] = row["Display_lang"]
            if int(row["StartQuestID"]):
                start_quest[int(row["ID"])] = int(row["StartQuestID"])
    with open(os.path.join(client_dir, "QuestV2.csv"), newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            questv2.add(int(row["ID"]))
    return item_class, names, start_quest, questv2


def read_races(client_dir):
    """Returns (alliance, horde, defined): masks of the client's PlayableRaceBits.

    defined holds every race's bit, neutral races included. EG Link and the
    ForeverCore database both write quest race masks in this bit layout.
    """
    alliance = horde = defined = 0
    classic = [0, 0]
    with open(os.path.join(client_dir, "ChrRaces.csv"), newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            side = int(row["Alliance"])
            bit = int(row["PlayableRaceBit"])
            if bit >= 0:
                defined |= 1 << bit
                if side == 0:
                    alliance |= 1 << bit
                elif side == 1:
                    horde |= 1 << bit
            if side in (0, 1) and int(row["ID"]) <= 8:
                classic[side] |= 1 << (int(row["ID"]) - 1)
    if classic != [CLASSIC_ALLIANCE_MASK, CLASSIC_HORDE_MASK]:
        sys.exit("ChrRaces gives classic masks %s, expected %d and %d"
                 % (classic, CLASSIC_ALLIANCE_MASK, CLASSIC_HORDE_MASK))
    return alliance, horde, defined


def side_opinion(mask, races):
    """Returns 1 or 2 when the mask, cut to the client's races, lies inside Alliance or Horde bits, else 0."""
    alliance, horde, defined = races
    mask &= defined
    if mask == 0:
        return 0
    if mask & ~alliance == 0:
        return SIDE_ALLIANCE
    if mask & ~horde == 0:
        return SIDE_HORDE
    return 0


def read_quest_cache(path):
    """Returns [(questID, start item)] for the quests in a questcache.wdb that have one."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"TSQW":
        sys.exit("%s is not a quest cache" % path)
    record_size = struct.unpack_from("<I", data, WDB_RECORD_SIZE_BYTE)[0]
    if record_size != WDB_FOREVER_RECORD_SIZE:
        sys.exit("%s has record size %d, not Forever's %d: its start items sit at another offset"
                 % (path, record_size, WDB_FOREVER_RECORD_SIZE))
    pairs, pos = [], WDB_HEADER_BYTES
    while pos + 8 <= len(data):
        quest_id, length = struct.unpack_from("<II", data, pos)
        pos += 8
        if quest_id == 0 and length == 0:
            break
        if length >= WDB_START_ITEM_BYTE + 4:
            item_id = struct.unpack_from("<I", data, pos + WDB_START_ITEM_BYTE)[0]
            if item_id:
                pairs.append((quest_id, item_id))
        pos += length
    return pairs


def read_forever(path):
    pairs = set()
    try:
        with open(path, newline="", encoding="ascii") as f:
            for row in csv.DictReader(f):
                pairs.add((int(row["quest_id"]), int(row["item_id"])))
    except FileNotFoundError:
        pass
    return pairs


def write_forever(path, pairs, names):
    with open(path, "w", newline="\n", encoding="ascii") as f:
        f.write("quest_id,item_id,item_name\n")
        for quest_id, item_id in sorted(pairs):
            name = names.get(item_id, "").encode("ascii", "replace").decode("ascii")
            f.write('%d,%d,"%s"\n' % (quest_id, item_id, name.replace('"', '""')))


def read_committed(path):
    """Returns {item: set of quests} parsed from the QUEST_ITEMS block of a committed table."""
    try:
        with open(path, encoding="ascii") as f:
            text = f.read()
    except FileNotFoundError:
        return {}
    body = text.split("ns.QUEST_ITEMS = {", 1)[-1].split("\n}", 1)[0]
    table = {}
    for m in re.finditer(r"\[(\d+)\]=(\d+|\{[\d,\s]*\})", body):
        quests = {int(x) for x in re.findall(r"\d+", m.group(2))}
        table[int(m.group(1))] = quests
    return table


class Pairs:
    """Item-quest pairs, each with the sources and kinds that gave it."""

    def __init__(self, item_class, names):
        self.item_class = item_class
        self.names = names
        self.known_quests = set()
        self.by_pair = collections.defaultdict(set)
        self.kinds = collections.defaultdict(set)
        self.dropped_items = collections.defaultdict(set)
        self.dropped_pairs = collections.defaultdict(set)

    def add(self, source, kind, quest_id, item_id, objective=False, gated=False):
        """Keeps one pair. A gated pair also needs its quest in known_quests."""
        if item_id <= 0 or quest_id <= 0:
            return
        if item_id not in self.item_class:
            self.dropped_items[source].add(item_id)
            return
        if gated and quest_id not in self.known_quests:
            self.dropped_pairs[(source, "quest in no other source")].add((item_id, quest_id))
            return
        if objective and self.item_class[item_id] != QUEST_ITEM_CLASS:
            self.dropped_pairs[(source, "asked-for item is not a quest item")].add((item_id, quest_id))
            return
        self.by_pair[(item_id, quest_id)].add(source)
        self.kinds[(source, kind)].add((item_id, quest_id))


def norm(name):
    return " ".join(name.lower().split())


def read_classic(path, pairs, races):
    """Adds the classic pairs; returns (quest IDs, repeat quests, {quest: mask opinions}, src items)."""
    quests = set()
    repeat, opinions, src_items = set(), collections.defaultdict(set), {}
    classic_names = {}
    rows = []
    expect = {
        "quest_template": (CLASSIC_QUEST_COLUMN_COUNT, CLASSIC_QUEST_COLUMNS),
        "item_template": (None, CLASSIC_ITEM_COLUMNS),
    }
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for table, row in read_tables(f, expect):
            if table == "quest_template":
                rows.append(row)
            else:
                classic_names[int(row[0])] = row[3]
    cq = CLASSIC_QUEST_COLUMNS
    renamed = pairs.dropped_pairs

    def add(quest_id, item_id, kind, objective):
        if item_id <= 0:
            return
        if item_id not in pairs.names:
            pairs.dropped_items["classic"].add(item_id)
            return
        if norm(pairs.names[item_id]) != norm(classic_names.get(item_id, "")):
            renamed[("classic", "item name differs from the client's")].add((item_id, quest_id))
            return
        pairs.add("classic", kind, quest_id, item_id, objective)

    for row in rows:
        quest_id = int(row[cq["entry"]])
        quests.add(quest_id)
        src = CLASSIC_SRC_ITEM_CORRECTIONS.get(quest_id, int(row[cq["SrcItemId"]]))
        if src > 0:
            src_items[quest_id] = src
        add(quest_id, src, "handed out", False)
        for name in ("ReqSourceId1", "ReqSourceId2", "ReqSourceId3", "ReqSourceId4"):
            add(quest_id, int(row[cq[name]]), "used up", False)
        for name in ("ReqItemId1", "ReqItemId2", "ReqItemId3", "ReqItemId4"):
            add(quest_id, int(row[cq[name]]), "asked for", True)
        if int(row[cq["SpecialFlags"]]) & CLASSIC_REPEATABLE_BIT:
            repeat.add(quest_id)
        flags = int(row[cq["QuestFlags"]])
        if flags & (FLAG_DAILY | FLAG_WEEKLY):
            repeat.add(quest_id)
        opinions[quest_id].add(side_opinion(int(row[cq["RequiredRaces"]]), races))
    return quests, repeat, opinions, src_items


def read_eg(roots, pairs, races):
    """Adds the EG Link pairs; returns ({quest: title}, repeat quests, opinions, the build folders read)."""
    builds = []
    for root in roots:
        found = sorted(d for d in os.listdir(root) if re.fullmatch(r"\d+(\.\d+)+", d))
        if not found:
            sys.exit("no build folders under %s" % root)
        builds += [(d, os.path.basename(os.path.normpath(root)), os.path.join(root, d)) for d in found]
    builds.sort()
    quests, repeat, opinions = {}, set(), collections.defaultdict(set)
    uses = collections.defaultdict(set)
    missing_datasets = []
    for build, product, folder in builds:
        with open(os.path.join(folder, "quests.enUS.json"), encoding="utf-8") as f:
            data = json.load(f)["quests"]
        for quest_id, rec in data.items():
            quest_id = int(quest_id)
            quests[quest_id] = rec["title"] if "title" in rec else ""
            flags = rec.get("flags") or 0
            if flags & (FLAG_DAILY | FLAG_WEEKLY):
                repeat.add(quest_id)
            if "raceMask" in rec:
                opinions[quest_id].add(side_opinion(int(rec["raceMask"], 16), races))
            pairs.add("eg", "handed out", quest_id, rec.get("startItemId") or 0)
            for obj in rec.get("objectives") or []:
                if obj.get("type") == "item" and obj.get("objectId"):
                    pairs.add("eg", "asked for", quest_id, obj["objectId"], objective=True)
            for drop in rec.get("itemDrops") or []:
                pairs.add("eg", "dropped", quest_id, drop.get("itemId") or 0)
        for name, handler in (("quest_scan.json", "scan"), ("item_uses.json", "uses")):
            path = os.path.join(folder, name)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if text.strip() == MISSING_DATASET_STUB:
                missing_datasets.append("%s/%s/%s" % (product, build, name))
                continue
            data = json.loads(text)
            if handler == "scan":
                for quest_id, value in (data.get("repeatable") or {}).items():
                    if value:
                        repeat.add(int(quest_id))
                for quest_id, value in (data.get("frequency") or {}).items():
                    if value:
                        repeat.add(int(quest_id))
            else:
                for quest_id, items in (data.get("quests") or {}).items():
                    for item_id in items:
                        uses[(int(quest_id), int(item_id))].add((product, build))
    for quest_id, item_id in sorted(uses):
        pairs.add("eg", "item used", quest_id, item_id)
    if missing_datasets:
        print("eg datasets the download holds only as a 404 stub, skipped: %s" % ", ".join(missing_datasets))
    return quests, repeat, opinions, builds


def read_tdb(path, pairs, races):
    """Adds the ForeverCore world database pairs; returns (quest IDs, repeat quests, opinions)."""
    expect = {
        "quest_template": (TDB_QUEST_COLUMN_COUNT, TDB_QUEST_COLUMNS),
        "quest_objectives": (TDB_OBJECTIVE_COLUMN_COUNT, TDB_OBJECTIVE_COLUMNS),
        "quest_template_addon": (TDB_ADDON_COLUMN_COUNT, TDB_ADDON_COLUMNS),
    }
    quests = set()
    repeat, opinions = set(), collections.defaultdict(set)
    c, o, a = TDB_QUEST_COLUMNS, TDB_OBJECTIVE_COLUMNS, TDB_ADDON_COLUMNS
    known = pairs.known_quests
    with open(path, encoding="utf-8", errors="replace") as f:
        for table, row in read_tables(f, expect):
            if table == "quest_template":
                quest_id = int(row[c["ID"]])
                quests.add(quest_id)
                pairs.add("tdb", "handed out", quest_id, int(row[c["StartItem"]]), gated=True)
                for name in ("ItemDrop1", "ItemDrop2", "ItemDrop3", "ItemDrop4"):
                    pairs.add("tdb", "dropped", quest_id, int(row[c[name]]), gated=True)
                if quest_id not in known:
                    continue
                if int(row[c["Flags"]]) & (FLAG_DAILY | FLAG_WEEKLY):
                    repeat.add(quest_id)
                if int(row[c["ResetByScheduler"]]):
                    repeat.add(quest_id)
                opinions[quest_id].add(side_opinion(
                    0 if row[c["AllowableRaces"]] == "NULL" else int(row[c["AllowableRaces"]]),
                    races))
            elif table == "quest_objectives":
                if int(row[o["Type"]]) == TDB_OBJECTIVE_TYPE_ITEM:
                    pairs.add("tdb", "asked for", int(row[o["QuestID"]]), int(row[o["ObjectID"]]),
                              objective=True, gated=True)
            else:
                quest_id = int(row[a["ID"]])
                if quest_id in known and int(row[a["SpecialFlags"]]) & (
                        TDB_SPECIAL_REPEATABLE | TDB_SPECIAL_MONTHLY):
                    repeat.add(quest_id)
    return quests, repeat, opinions


def pack(pieces, indent="  "):
    lines, cur = [], indent
    for piece in pieces:
        if len(cur) + len(piece) > LINE_WIDTH:
            lines.append(cur.rstrip())
            cur = indent
        cur += piece + " "
    if cur.strip():
        lines.append(cur.rstrip())
    return lines


def lua_string(text, indent="  "):
    """Returns text as one Lua string table entry, joined with .. so that each line fits."""
    chunks, cur = [], ""
    for word in text.split(" "):
        piece = " " + word if chunks or cur else word
        if cur and len(cur) + len(piece) > LINE_WIDTH - 12:
            chunks.append(cur)
            cur = piece
        else:
            cur += piece
    chunks.append(cur)
    lines = [indent + ("  .. " if i else "") + json.dumps(chunk) for i, chunk in enumerate(chunks)]
    lines[-1] += ","
    return lines


def entry_pieces(item_id, owners):
    """Returns one item's table entry as strings that each fit on a line."""
    if len(owners) == 1:
        return ["[%d]=%d," % (item_id, owners[0])]
    pieces, cur = [], "[%d]={" % item_id
    for i, quest_id in enumerate(owners):
        token = "%d%s" % (quest_id, "}," if i == len(owners) - 1 else ",")
        if len(cur) + len(token) > LINE_WIDTH - 4:
            pieces.append(cur)
            cur = ""
        cur += token
    pieces.append(cur)
    return pieces


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--classicdb", required=True)
    p.add_argument("--eglink", required=True, action="append")
    p.add_argument("--tdb")
    p.add_argument("--client", required=True)
    p.add_argument("--forever", required=True)
    p.add_argument("--questcache")
    p.add_argument("--out", required=True)
    p.add_argument("--committed")
    p.add_argument("--commit", default=DEFAULT_CLASSIC_COMMIT)
    p.add_argument("--eg-commit", default=DEFAULT_EG_COMMIT)
    p.add_argument("--tdb-release", default=DEFAULT_TDB_RELEASE)
    p.add_argument("--client-build", default=DEFAULT_CLIENT_BUILD)
    a = p.parse_args()

    item_class, names, start_quest, questv2 = read_client(a.client)
    races = read_races(a.client)
    pairs = Pairs(item_class, names)
    committed = read_committed(a.committed or a.out)

    classic_quests, classic_repeat, classic_ops, classic_src = read_classic(a.classicdb, pairs, races)
    eg_quests, eg_repeat, eg_ops, eg_builds = read_eg(a.eglink, pairs, races)
    pairs.known_quests = questv2 | classic_quests | set(eg_quests)
    tdb_quests, tdb_repeat, tdb_ops = set(), set(), {}
    if a.tdb:
        tdb_quests, tdb_repeat, tdb_ops = read_tdb(a.tdb, pairs, races)

    for item_id in sorted(start_quest):
        pairs.add("client", "starts quest", start_quest[item_id], item_id)

    forever = read_forever(a.forever)
    if a.questcache:
        agree = differ = 0
        for quest_id, item_id in read_quest_cache(a.questcache):
            if item_id not in names:
                sys.exit("quest cache start item %d of quest %d is not a client item; wrong offset?"
                         % (item_id, quest_id))
            if quest_id in classic_src:
                if classic_src[quest_id] == item_id:
                    agree += 1
                else:
                    differ += 1
                    print("  cache differs: quest %d cache item %d, classic item %d"
                          % (quest_id, item_id, classic_src[quest_id]))
            forever.add((quest_id, item_id))
        print("quest cache vs classic start items: %d agree, %d differ" % (agree, differ))
        write_forever(a.forever, forever, names)
    for quest_id, item_id in sorted(forever):
        pairs.add("cache", "quest cache", quest_id, item_id)

    by_item = collections.defaultdict(set)
    for item_id, quest_id in pairs.by_pair:
        by_item[item_id].add(quest_id)
    quest_ids = {q for qs in by_item.values() for q in qs}

    lost_items = sorted(i for i in committed if i not in by_item and i in item_class)
    lost_pairs = sorted((i, q) for i, qs in committed.items() if i in item_class and i in by_item
                        for q in qs - by_item[i])
    if len(by_item) < MIN_ITEMS:
        sys.exit("output has %d items, fewer than the committed table's %d" % (len(by_item), MIN_ITEMS))
    if lost_items or lost_pairs:
        sys.exit("committed table items missing: %s; pairs missing: %s" % (lost_items[:20], lost_pairs[:20]))

    repeat_sources = {"classic": classic_repeat, "eg": eg_repeat, "tdb": tdb_repeat}
    repeats = sorted(quest_ids & (classic_repeat | eg_repeat | tdb_repeat))

    mask_sources = {"classic": classic_ops, "eg": eg_ops, "tdb": tdb_ops}
    opinions = collections.defaultdict(set)
    for source_ops in mask_sources.values():
        for quest_id, ops in source_ops.items():
            opinions[quest_id] |= ops
    side = {}
    for quest_id in sorted(quest_ids):
        ops = opinions.get(quest_id)
        confirmed = quest_id in classic_ops or quest_id in eg_ops
        if confirmed and len(ops) == 1 and next(iter(ops)) in (SIDE_ALLIANCE, SIDE_HORDE):
            side[quest_id] = next(iter(ops))

    items_pieces = []
    for item_id in sorted(by_item):
        items_pieces.extend(entry_pieces(item_id, sorted(by_item[item_id])))
    repeat_pieces = ["[%d]=true," % q for q in repeats]
    side_pieces = ["[%d]=%d," % (q, side[q]) for q in sorted(side)]

    sources = [
        "Data from Efficient Games (https://efficient.games), licensed under CC BY 4.0"
        " (https://creativecommons.org/licenses/by/4.0/). EG Link quest data,"
        " github.com/JIVESCORP/eg-link-output-wowf, commit %s, products %s."
        % (a.eg_commit, ", ".join(sorted({product for _, product, _ in eg_builds}))),
        "cmangos classic-db, licensed under GPL-3.0. github.com/cmangos/classic-db, commit %s." % a.commit,
    ]
    if a.tdb:
        sources.append("ForeverCore world database, licensed under GPL-2.0. github.com/Karrz1/ForeverCore,"
                       " release %s." % a.tdb_release)
    sources.append("WoW Forever client %s tables Item, ItemSparse, ChrRaces and QuestV2." % a.client_build)

    links = ["https://github.com/cmangos/classic-db"]
    if a.tdb:
        links.append("https://github.com/Karrz1/ForeverCore")
    header = [
        "-- Generated by tools/gen_quest_items.py. Do not edit.",
        "-- Built from https://github.com/JIVESCORP/eg-link-output-wowf,",
        "-- %s," % " and ".join(links),
        "-- the Forever client's tables and tools/forever_quest_items.csv, read from a Forever client's",
        "-- quest cache. The data was changed: reduced to item, quest and faction numbers and combined,",
        "-- every pair kept from every source. QUEST_SOURCES: each source's credit and licence.",
        "-- QUEST_ITEMS: itemID -> the quest, or the list of quests, that hands the item out, uses it up,",
        "-- drops it or asks for it. QUEST_REPEATS: quests any source marks as doable more than once.",
        "-- QUEST_SIDE: quests one faction alone can take (1 Alliance, 2 Horde), where all sources agree.",
        "local _, ns = ...",
        "ns.QUEST_SOURCES = {",
    ]
    for source in sources:
        header += lua_string(source)
    header.append("}")
    out = header + ["ns.QUEST_ITEMS = {"] + pack(items_pieces) + ["}", "ns.QUEST_REPEATS = {"]
    out += pack(repeat_pieces) + ["}", "ns.QUEST_SIDE = {"] + pack(side_pieces) + ["}", ""]
    text = "\n".join(out)
    text.encode("ascii")
    for line in text.split("\n"):
        if len(line) > LINE_WIDTH:
            sys.exit("line over %d characters: %s" % (LINE_WIDTH, line[:60]))
    with open(a.out, "w", encoding="ascii", newline="\n") as f:
        f.write(text)

    print("quests read: classic %d, eg %d (%d builds), tdb %d (%d known to another source), "
          "client QuestV2 %d" % (len(classic_quests), len(eg_quests), len(eg_builds), len(tdb_quests),
                                 len(tdb_quests & pairs.known_quests), len(questv2)))
    client_unknown = {q for q in start_quest.values()} - pairs.known_quests
    print("client StartQuestID quests known to no other source: %d (their pairs are kept)"
          % len(client_unknown))
    gated = pairs.dropped_pairs[("tdb", "quest in no other source")]
    gated_alone = {p for p in gated if p[0] not in by_item}
    print("TDB gate: %d ForeverCore pairs left out because their quest is in no other source "
          "(QuestV2, EG Link, cmangos classic): %d would tie an item nothing else ties (%d items), "
          "%d would add a quest to an item already tied (%d items)"
          % (len(gated), len(gated_alone), len({i for i, q in gated_alone}),
             len(gated) - len(gated_alone), len({i for i, q in gated - gated_alone})))
    print("pairs by source and kind:")
    for source in SOURCES:
        for kind in sorted(k for s, k in pairs.kinds if s == source):
            print("  %-7s %-14s %d" % (source, kind, len(pairs.kinds[(source, kind)])))
    print("pairs by source, all kinds, and pairs only that source gives:")
    for source in SOURCES:
        total = sum(1 for s in pairs.by_pair.values() if source in s)
        unique = sum(1 for s in pairs.by_pair.values() if s == {source})
        items_only = len({i for (i, q), s in pairs.by_pair.items() if s == {source}}
                         - {i for (i, q), s in pairs.by_pair.items() if s != {source}})
        print("  %-7s pairs %d, only this source %d, items only this source ties %d"
              % (source, total, unique, items_only))
    print("dropped:")
    for source in SOURCES:
        if pairs.dropped_items[source]:
            print("  %-7s items not in the client: %d" % (source, len(pairs.dropped_items[source])))
    for (source, why), dropped in sorted(pairs.dropped_pairs.items()):
        print("  %-7s pairs, %s: %d" % (source, why, len(dropped)))
    quest_class = {i for i, c in item_class.items() if c == QUEST_ITEM_CLASS}
    covered = quest_class & set(by_item)
    forever_class = {i for i in quest_class if i >= FOREVER_ITEM_ID_FLOOR}
    both_sides = sum(1 for i in covered
                     if {side.get(q) for q in by_item[i]} >= {SIDE_ALLIANCE, SIDE_HORDE})
    print("quest-class items covered: %d of %d; item IDs >= %d: %d of %d"
          % (len(covered), len(quest_class), FOREVER_ITEM_ID_FLOOR,
             len(forever_class & covered), len(forever_class)))
    print("quest-class items with an Alliance-only and a Horde-only quest: %d" % both_sides)
    unseen = {q for q in quest_ids if q not in questv2 and q not in eg_quests}
    print("quests in the table that are in neither QuestV2 nor EG Link: %d; items tied only to such: %d"
          % (len(unseen), sum(1 for qs in by_item.values() if qs <= unseen)))
    print("sided quests whose only source of a race mask is: %s" % ", ".join(
        "%s %d" % (name, sum(1 for q in side if q in ops and not any(
            q in other for n2, other in mask_sources.items() if n2 != name)))
        for name, ops in mask_sources.items()))
    print("repeat quests by source (all quests, then those in the table): %s" % ", ".join(
        "%s %d/%d" % (n, len(s), len(s & quest_ids)) for n, s in repeat_sources.items()))
    print("committed table: %d items, none lost" % len(committed))
    print("emitted items: %d, pairs: %d, repeat quests: %d, sided quests: %d (%d Alliance, %d Horde), bytes: %d"
          % (len(by_item), sum(len(v) for v in by_item.values()), len(repeats), len(side),
             sum(1 for v in side.values() if v == SIDE_ALLIANCE),
             sum(1 for v in side.values() if v == SIDE_HORDE), len(text)))


if __name__ == "__main__":
    main()
