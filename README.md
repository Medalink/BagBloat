# Bag Bloat

Bag Bloat checks the quest items in your bags and bank on WoW Forever and tells you which
ones you can delete. It calls an item safe to delete only when it can prove that
every quest known to use the item is completed. It keeps everything else.

Every quest item gets one of these labels, in its tooltip and in the Bag Bloat
window:

| Label | Meaning |
| --- | --- |
| Quest done | You completed every quest known to use the item, and no quest in your log uses it. Safe to delete. |
| Quest to do | A quest known to use the item is not completed, or can be done again. Keep it. |
| Account bank | You completed its quests, but the item is in the account bank, where another character can take it. Keep it. |
| Gray quest | The item starts a quest you have not done that is gray for your level. You can still do the quest, so it is not marked safe to delete. |
| Quest unknown | A quest item that is not proven safe to delete. No source lists a quest for it, or Bag Bloat could not check your whole quest log. Keep it unless you know it is a leftover. |
| Starts a quest | The item starts a quest you have not done and that still gives experience. |
| Hidden quest | The item starts a quest that has no name, which is how the game hides a quest. Keep it. |
| Secret quest | The item belongs to a known secret quest chain, such as the Dawn Waker chain the Skyborne ring starts, the Stone Key, the Bloody Map, the Coldflame Saber, Lyn the Ignored, Ta'shkal or the Malignant Root. Always kept. |
| Kept by you | You chose Keep for the item in the window. It stays kept unless a quest in your log needs it. |
| On quest | A quest in your log needs the item. That includes an item the quest handed you to deliver. |

An item you hide from the window is labeled Hidden by you. It gets no tooltip line and no bag icon.

In your bags, each quest item also gets a corner icon: a red X when it is safe
to delete (Quest done), a green check when a quest in your log needs it (On
quest), and a question mark for every other label. This works in the game's own
bags and bank and in EllesmereUI Bags and its bank.

## What is safe to delete

Bag Bloat calls an item safe to delete only when all of these are true:

- The game says the item is a quest item or that it starts a quest.
- Bag Bloat knows at least one quest for it: the quest the game says it starts,
  or a quest in the built-in table that your faction can take.
- You completed every one of those quests, and none of them can be done again.
- No quest in your log uses the item, and Bag Bloat could read your whole quest
  log. A folded header in the quest log hides its quests from addons, so nothing
  is called safe while one is folded.
- The item is not in the account bank.

Every other quest item is kept. Bag Bloat checks an item again against a fresh
scan right before it deletes it.

One limit remains. Bag Bloat cannot know about a quest that none of its sources
list. If an item it called safe turns out to be needed, run `/bloat why` on the
item and report the text.

A quest can hand you an item to deliver without listing it as an objective, and
deleting that item abandons the quest. Such an item shows as On quest when Bag
Bloat can tie it to the quest: by its built-in table of quest items, the quest's
item button, an objective that names it, having seen you accept the quest, or
the quest's summary.

## The tooltip shows the reason

The tooltip of a quest item shows its label and what the label is based on:

- Quest done, Quest to do and Account bank list each known quest as Completed,
  Not completed or Can be done again. The tooltip lists up to four quests and
  counts the rest.
- On quest names the quest and how the item was matched to it, for example
  `Matched by: quest item table` or `Matched by: objective text`.
- Quest unknown says what is missing: no source lists a quest for the item, its
  name has not loaded, or a folded header hides part of your quest log.

Hold Alt while hovering a quest item to add the quest IDs, the status, your
objective progress and the item ID. In combat the tooltip shows only the label
and the quest.

## Quest data sources

The built-in table lists 3,425 items with the quests that hand each one out, use
it up, drop it or ask for it. That is 4,546 item and quest pairs. It covers 3,108
of the 4,068 quest items in client build 1.60.1.71037, and 907 of the 1,368 with
an item ID of 150000 or higher, the range of Forever's own items. It also lists
616 quests that can be done more than once and 757 quests that only one faction
can take.

`tools/gen_quest_items.py` builds the table and keeps every pair from every
source:

- EG Link quest data. Data from Efficient Games (https://efficient.games),
  licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). It is
  collected from the live game and covers Forever's own quests.
- The cmangos classic database (https://github.com/cmangos/classic-db), GPL-3.0,
  checked against the game client's item names.
- The ForeverCore world database (https://github.com/Karrz1/ForeverCore),
  GPL-2.0.
- The game client's item, quest and race tables.
- `tools/forever_quest_items.csv`, read from a game client's quest cache. Run the
  tool with `--questcache` to add the quests your own client has seen.

The data was changed: it was reduced to item, quest and faction numbers and
combined. THIRD-PARTY.md names the commit or release of each source and the date
it was checked. `/bloat credits` prints the sources in the game.

Open the window with `/bloat`, `/bagbloat` or the addon compartment button next
to the minimap. Click a row to pick the item up, then click outside your bags to
delete it through the game's own confirmation. Shift-click a row to link the
item in chat. Right-click a row to keep the item, hide it, or delete it. Bag
Bloat deletes an item only when you click Delete, one item per click, and only
items marked safe to delete.

The window groups items as follows, in this order:

- Ready to turn in: items for quests in your log that you can turn in now.
- Your current zone, then the other zones A to Z, by the zone of each item's quest.
- Other quest items: items with no zone, such as Quest unknown items.
- Safe to delete.
- Hidden by you. This group starts folded.

An item that starts a quest you have not picked up is listed under the zone
where that quest is turned in, for the 160 classic quests the bundled table
knows. The table is built from pfQuest data (MIT, see THIRD-PARTY.md) by
`tools/gen_quest_zones.py`. Other quest-starting items stay under Other quest
items.

Click a group's header to fold or unfold it; it remembers which groups you
folded. The search box at the top right filters the list by item name, quest
title or zone, and shows every match while it has text. Escape clears the text,
then closes the window.

Bank items stay in the window from your last bank visit, marked (bank), so you
can see them away from the bank. When you enter a zone that has quest items for
it in your bank, Bag Bloat prints one chat line about it. While the bank is
open, Bank on a group's header moves its items to the bank and Take moves them
back to your bags.

The Delete button on the Safe to delete group asks twice. The first click
changes it to Sure?, and each click after that deletes the next item in the
group, one per click. It disarms 10 seconds after your last click or when you
close the window. The By zone box switches back to one list. Drag the
bottom-right corner to resize the window; it remembers its size. The window
uses the Expressway font when EllesmereUI or SharedMedia has it.

When your bags fill up and some quest items in them are safe to delete, Bag
Bloat prints one chat line saying how many, at most every two minutes.

Keep and hide choices are saved per character.

## Settings

Bag Bloat has a page in the game's settings, under AddOns. `/bloat options`
opens it.

| Setting | Default | What it does |
| --- | --- | --- |
| Open with the bank | On | Opens the window when you open your bank and closes it when you leave. |
| Open with your bags | Off | Opens the window when you open your bags and closes it with them. Works with the game's bags and EllesmereUI Bags. |
| Group by zone | On | The same switch as the By zone box in the window. |
| Chat line for banked items | On | The line about quest items in your bank when you enter their zone. |
| Chat line when bags fill up | On | The line about items that are safe to delete when your bags fill up. |

The window does not open by itself in combat; it opens when combat ends if the
bank or bags are still open. If you close a window that opened
by itself, it stays closed until you next open the bank or your bags. A window
you opened yourself is never closed for you.

## Why an item has its label

`/bloat why` opens a box with what the game reports for one item and how each
rule decided its label and zone. It lists every quest the table knows for the
item, whether each one is finished, and whether the item is safe to delete. Type
`/bloat why` while hovering an item in your bags or in the window, or add an
item link or item ID after `why`. Press Ctrl+C to copy the text, for example
into a bug report. It does not work in combat.

## Releasing

Pushing a tag publishes: GitHub Actions runs the BigWigs packager, which uploads
to CurseForge once the TOC has `## X-Curse-Project-ID` and the repository has a
`CF_API_KEY` secret.

```
git tag v0.1.0
git push origin v0.1.0
```
