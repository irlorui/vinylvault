# 🎼🎸 VinylVault — How to Play

VinylVault is a music trivia game where you build a timeline of songs by ear.
Just listen and guess where each track belongs in history!

![VinylVault Main Screen](images/main_page.png)

---

## ⚙️ Configuration

Before starting, click **CONFIG** to customise the game:

| Setting | Description | Default |
|---------|-------------|---------|
| **Device** | The Spotify device that will play the music. You can choose between all devices where you are logged in on Spotify and it is open and active. | — |
| **Points to win** | How many correct placements are needed to win. | 10 |
| **Players** | Number of players in this game (1–4). Adding players creates a name field for each one. | 1 |
| **Player names** | Display name for each player, shown in the game header. | Player 1, Player 2, … |

> 💡 You must select a device before START becomes available.

> 💡 If you used **▶ Play** from the Song Catalog, the game will apply that song filter on top of any playlist selection you make in CONFIG.

![VinylVault Config Menu](images/config_options.png)

---


## 🗂️ Song Catalog

Click **CATALOG** button in the main page to access a dasboard that dispalys information about the current song catalog. This lets you explore your music library and optionally narrow down which songs are used in your next game.

![Analytics dasboard](images/analytics_dashboard.png)

### ➕ Add new playlists

The button **+ Add Playlist** opens a dialog where you can paste a Spotify playlist URL, URI, or bare ID to import it into the catalog. A progress bar tracks the import; once done, click **Refresh Catalog** to see the updated song count. The playlist is automatically saved to `data/playlists.csv` for future runs.

![Imported playlist popup window](images/imported_playlist_popup.png)


> ⚠️ When adding playlists, **avoid compilation albums**.

VinylVault uses each track's **album release year**, not the song's original release year. Tracks from **compilation albums** (greatest hits, soundtracks, etc.) will show the compilation's release year, which can be decades off from when the song was first recorded — making the game unfair.

The example below shows incorrect years caused by this:

![Compilation and versions song showing wrong Year](images/compilation_and_versions.png)

| Track | Problem | Fix |
|-------|---------|-----|
| Elvis Presley — *Suspicious Minds* | Sourced from a compilation | Add the original album version to the playlist instead |
| Beethoven — classical works | No original release year exists | No fix available — avoid Classical Music playlists |

> ⚠️ **Avoid compilation albums in your playlist.** Remastered editions are fine — they usually retain the original album year.

---

### Filters

| Filter | How it works |
|--------|-------------|
| **Playlists** | Multi-select dropdown — choose one or more playlists, or use **All** / **None** shortcuts |
| **Genres** | Multi-select dropdown with a track count badge per genre — select any combination |
| **Year Range** | Numeric From / To fields — pre-filled with the earliest and latest years in your library |

After applying the filters you can use the buttons:
- **Apply** — refreshes the metrics and charts for your current filter without leaving the page.
- **▶ Play** — sends the active filter to the game and takes you back to the main screen, where the game will only draw songs that match your selection. If all playlists or all genres are selected, that dimension is treated as "no filter" (the full library is used).

> 💡 Clicking **▶ Play** with no filters active (everything selected) is equivalent to playing with your full library.

---

## 🚀 Starting a game

On main page, hit **START** and each player gets their own random reference year (anywhere from 1960 to today).
That year becomes their **anchor card** — the first card on their timeline, and their first point.

Players take turns in the order they were named in CONFIG. The current player is highlighted in the topbar.

---

## 🎧 Each turn

Click **NEW SONG** to draw a card for the current player. The song starts playing from Spotify and a face-down card appears in the staging area. You can toggle **PLAY / PAUSE** as many times as you want before committing.

![VinylVault Round Flow](images/main_game_logic.png)

> 💡 Each player has their own independent timeline. You will never get a song that is already on the current player's timeline.

---

## 🖱️ Placing your card

Drag the face-down card from the staging area and drop it between any two cards in the timeline.

Changed your mind? No problem — drag the card again to a different spot.
The **REVEAL** button only lights up once the card is somewhere in the timeline.

![VinylVault Placing a card](images/place_card.png)

---

## ✅ Revealing your answer

Click **REVEAL**. The game checks whether the song's actual release year fits the position you chose.

- 🟢 **Correct.** The card flips and stays in the timeline. The current player scores a point!
- 🔴 **Wrong.** The card shakes red and disappears. Score stays the same.

### After a correct reveal

The **+1 WILDCARD**, **NEXT TURN** and **REPORT CARD** buttons appear. The current player can:
1. Optionally click **+1 WILDCARD** if they (or someone else at the table) correctly named the song title **and** artist before the reveal.
2. Click **NEXT TURN** to pass to the next player.
3. Click **REPORT CARD** if something is wrong with the song (see [Reporting a song](#-reporting-a-song)).

### After a wrong reveal

A popup shows the song's title, artist and year. With 2 or more players it also announces who plays next.

- Click **NEXT TURN** to end the turn and draw the next song.
- Click **REPORT** if something is wrong with the song (see [Reporting a song](#-reporting-a-song)).

![VinylVault Correct Card](images/correct_card_placement.png)

---

## 🚩 Reporting a song

Is the year wrong, or does a song not belong in the game? You can report it right after the reveal, whether your placement was right or wrong:

- **After a correct reveal:** click **REPORT SONG**.
- **After a wrong reveal:** click **REPORT SONG** in the popup.

TODO: add a screenshot

Then choose what to do with the song:

| Action | What it does | Can the song appear again? |
|--------|--------------|----------------------------|
| **CORRECT YEAR** | Saves the year you type and marks the song as reviewed | ✅ Yes, from the next game, with the new year |
| **DELETE SONG** | Removes the song from your catalog | ❌ No |
| **REPORT FOR LATER** | Keeps the song but marks it as waiting for review | ⏸️ Not until it has been reviewed |

The year must be a 4-digit number between **1900** and the **current year**, and different from the one shown.

Before anything changes, the game asks you to **confirm**. Click **BACK** to choose something else or **CANCEL** to leave the song as it is. A message then tells you when the action is done.

### What happens to the turn

A reported card doesn't count, whichever action you choose:

- The card is removed. If it had scored a point, the point is taken back.
- Click **CONTINUE** and the **same player** gets a new song.

> 💡 Your choices are saved in `reported_songs.sql`, next to your database, and applied again on every ETL run, so importing playlists doesn't undo them. The file stays on your computer. See [ETL Pipeline](etl.md#9-apply-reported-songs-srcetlreported_songspy) for details.

> ⚠️ Songs can't be reported while a playlist import is running. Wait for it to finish and try again.

---

## 🃏 Wildcards

Wildcards are bonus tokens each player can earn and spend independently.

### Earning a wildcard

After a correct reveal, the **+1 WILDCARD** button is shown alongside **NEXT TURN**.
If any player at the table correctly named the song's title **and** artist before the reveal, click **+1 WILDCARD** to award one token to the current player before ending the turn.
The button disappears when NEXT TURN is clicked, so don't forget!

### Spending a wildcard

Not feeling a song? The current player can click **SKIP** to burn one wildcard and immediately draw a fresh track.
The button is right next to PLAY — no need to place the card first.
SKIP is greyed out when the current player's wildcard count is zero.

> 💡 Wildcards are per-player and carry over between turns — stock up on easy songs and spend them on the tricky ones!

---

## 🔄 Full game flow

```
         ┌─────────┐
         │  START  │
         └────┬────┘
              │  fetch one reference year per player + init players
              ▼
    ┌───────────────────────────────┐
    │  each player's timeline:      │  score = 1
    │  [own REF year]               │
    │  NEW SONG (Player 1's turn)   │
    └────────────┬──────────────────┘
                 │ click NEW SONG
                 ▼
    ┌──────────────────────────────┐
    │  song card drawn             │  (face-down, draggable)
    │  PLAY / PAUSE / SKIP         │  SKIP available if wildcards > 0
    └──────┬──────────────┬────────┘
           │              │ click SKIP (uses 1 wildcard)
           │              └──────────► draw new song
           │ drag to timeline
           ▼
    ┌──────────────────┐
    │  card placed     │  REVEAL enabled
    │  (re-drag to     │  PLAY / PAUSE still works
    │   change mind)   │
    └────────┬─────────┘
             │ click REVEAL
             ▼
         ┌───┴───┐
    ✅ correct?  ❌ wrong?
         │              │
         ▼              ▼
  card stays in    card shakes red
  timeline          and disappears
  score + 1
         │              │
         ▼              ▼
  [+1 WILDCARD?]   wrong popup:
  [NEXT TURN]      [NEXT TURN]
  [REPORT CARD?]   [REPORT?]
         │              │   (reported: card discarded,
         │              │    same player draws again)
         └──────┬─────────┘
                │  next player's turn
                ▼
         score = WIN?
          ┌────┴────┐
         YES        NO
          │          │
          ▼          ▼
   🎉 [Name] wins!  NEW SONG
   PLAY AGAIN
```

---

## 🏆 Winning

The first player to reach the **Points to win** target (default: 10) wins the game!

Their name is shown on the win screen. Hit **PLAY AGAIN** to start fresh for all players — new reference year, clean timelines.

![VinylVault Win Screen](images/win_game.png)

---

## 🧠 Tips

- 🔍 **Listen for clues** — production style, instrumentation, and vocal tone all hint at the era.
- ❓ **Re-drag before you commit** — you can move the card as many times as you want before clicking REVEAL.
- 🎶 **Keep the music going** — the song keeps playing after a correct reveal, so you can enjoy it while you line up your next pick.
- 🃏 **Call it out loud** — wildcards only land if someone names both the title *and* the artist before REVEAL. No silent victories!
- 💸 **Save wildcards for nightmares** — that one obscure B-side from 1973 is coming. You'll want the escape hatch ready.
- 👀 **Watch the chips** — the topbar shows every player's score as `current/target`. Keep an eye on who's closing in on the win!
