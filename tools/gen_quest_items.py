#!/usr/bin/env python3
# Generates Bag Bloat's QuestItems.lua: itemID -> the quests that hand the item
# out, use it up, or ask for it, so the addon can tie an item to a quest in the
# log by ID.
#
# Rerun (from the addon repo root; paths are examples):
#   python -I tools/gen_quest_items.py \
#       --classicdb <ClassicDB_1_12_1_*.sql.gz from cmangos/classic-db Full_DB/> \
#       --item <Item.csv from the Forever client> \
#       --itemsparse <ItemSparse.csv from the Forever client> \
#       --forever tools/forever_quest_items.csv \
#       --out QuestItems.lua [--commit <classic-db sha>]
#
# Add --questcache <Cache/WDB/enUS/questcache.wdb of a Forever client> to first
# add that cache's quest start items to the --forever file. The cache holds
# what the server sent for the quests that client has seen, Forever's own
# quests included.
#
# Standard library only, deterministic. The inputs are parsed as data and never
# executed.

import argparse
import csv
import gzip
import struct
import sys

csv.field_size_limit(1 << 28)

QUEST_ITEM_CLASS = 12
LINE_WIDTH = 100
WDB_HEADER_BYTES = 24
WDB_RECORD_SIZE_BYTE = 12
WDB_FOREVER_RECORD_SIZE = 12296
WDB_START_ITEM_BYTE = 96

# quest_template columns in the cmangos classic dump.
COL_ENTRY = 0
COL_SRC_ITEM = 27
COLS_REQ_ITEM = (40, 41, 42, 43)
COLS_REQ_SOURCE = (48, 49, 50, 51)
QUEST_COLUMNS = 130
# item_template columns.
COL_ITEM_ENTRY = 0
COL_ITEM_NAME = 3

CLASSIC_SRC_ITEM_CORRECTIONS = {9018: 22047}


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


def read_classic(path):
    """Returns (quests, item_names): quests is [(questID, src, [req source], [req item])]."""
    quests, item_names = [], {}
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("INSERT INTO `quest_template`"):
                for row in sql_rows(line):
                    if len(row) != QUEST_COLUMNS:
                        sys.exit("quest_template row has %d columns, expected %d" % (len(row), QUEST_COLUMNS))
                    quest_id = int(row[COL_ENTRY])
                    quests.append((
                        quest_id,
                        CLASSIC_SRC_ITEM_CORRECTIONS.get(quest_id, int(row[COL_SRC_ITEM])),
                        [int(row[c]) for c in COLS_REQ_SOURCE],
                        [int(row[c]) for c in COLS_REQ_ITEM],
                    ))
            elif line.startswith("INSERT INTO `item_template`"):
                for row in sql_rows(line):
                    item_names[int(row[COL_ITEM_ENTRY])] = row[COL_ITEM_NAME]
    return quests, item_names


def read_client(item_csv, itemsparse_csv):
    item_class, names = {}, {}
    with open(item_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            item_class[int(row["ID"])] = int(row["ClassID"])
    with open(itemsparse_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            names[int(row["ID"])] = row["Display_lang"]
    return item_class, names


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


def norm(name):
    return " ".join(name.lower().split())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--classicdb", required=True)
    p.add_argument("--item", required=True)
    p.add_argument("--itemsparse", required=True)
    p.add_argument("--forever", required=True)
    p.add_argument("--questcache")
    p.add_argument("--out", required=True)
    p.add_argument("--commit", default="unknown")
    a = p.parse_args()

    quests, classic_names = read_classic(a.classicdb)
    item_class, names = read_client(a.item, a.itemsparse)

    by_item = {}
    counts = {"handed out": 0, "used up": 0, "asked for": 0}
    dropped_item, renamed = set(), {}

    def add(quest_id, item_id, kind, quest_class_only):
        if item_id <= 0:
            return
        if item_id not in names:
            dropped_item.add(item_id)
            return
        if norm(names[item_id]) != norm(classic_names.get(item_id, "")):
            renamed[item_id] = (classic_names.get(item_id, ""), names[item_id])
            return
        if quest_class_only and item_class.get(item_id) != QUEST_ITEM_CLASS:
            return
        owners = by_item.setdefault(item_id, set())
        if quest_id not in owners:
            owners.add(quest_id)
            counts[kind] += 1

    classic_src = {}
    for quest_id, src, req_source, req_item in quests:
        if src > 0:
            classic_src[quest_id] = src
        add(quest_id, src, "handed out", False)
        for item_id in req_source:
            add(quest_id, item_id, "used up", False)
        for item_id in req_item:
            add(quest_id, item_id, "asked for", True)

    forever = read_forever(a.forever)
    if a.questcache:
        agree = differ = 0
        for quest_id, item_id in read_quest_cache(a.questcache):
            if item_id not in names:
                sys.exit("quest cache start item %d of quest %d is not a client item; wrong offset?" % (item_id, quest_id))
            if quest_id in classic_src:
                if classic_src[quest_id] == item_id:
                    agree += 1
                else:
                    differ += 1
                    print("  cache differs: quest %d cache item %d, classic item %d" % (quest_id, item_id, classic_src[quest_id]))
            if quest_id not in by_item.get(item_id, ()):
                forever.add((quest_id, item_id))
        print("quest cache vs classic start items: %d agree, %d differ" % (agree, differ))
        write_forever(a.forever, forever, names)
    forever_added = 0
    for quest_id, item_id in sorted(forever):
        if item_id in names and quest_id not in by_item.get(item_id, ()):
            by_item.setdefault(item_id, set()).add(quest_id)
            forever_added += 1

    lines, cur = [], "  "
    for item_id in sorted(by_item):
        for piece in entry_pieces(item_id, sorted(by_item[item_id])):
            if len(cur) + len(piece) > LINE_WIDTH:
                lines.append(cur.rstrip())
                cur = "  "
            cur += piece + " "
    if cur.strip():
        lines.append(cur.rstrip())

    out = [
        "-- Generated by tools/gen_quest_items.py. Do not edit.",
        "-- itemID -> the quest, or the list of quests, that hands the item out, uses it up or asks for it.",
        "-- Derived from cmangos classic-db (GPL-3.0), commit %s," % a.commit,
        "-- checked against the Forever client's item names, plus tools/forever_quest_items.csv, read from a",
        "-- Forever client's quest cache.",
        "local _, ns = ...",
        "ns.QUEST_ITEMS = {",
    ] + lines + ["}", ""]
    text = "\n".join(out)
    text.encode("ascii")
    with open(a.out, "w", encoding="ascii", newline="\n") as f:
        f.write(text)

    print("classic quests read: %d" % len(quests))
    for kind in ("handed out", "used up", "asked for"):
        print("pairs, %s: %d" % (kind, counts[kind]))
    print("pairs from the Forever file: %d" % forever_added)
    print("dropped, item not in the client: %d" % len(dropped_item))
    print("dropped, item name differs: %d" % len(renamed))
    for item_id in sorted(renamed)[:40]:
        print("  item %d classic=%r client=%r" % ((item_id,) + renamed[item_id]))
    print("emitted items: %d, pairs: %d, bytes: %d" % (
        len(by_item), sum(len(v) for v in by_item.values()), len(text)))


if __name__ == "__main__":
    main()
