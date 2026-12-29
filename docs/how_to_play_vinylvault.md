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
| **Lightning rounds** | Turns [lightning rounds](#-lightning-rounds) on or off. They need 2 or more players. | On |
| **Soundtrack rounds** | Turns [soundtrack rounds](#-soundtrack-rounds) on or off. They need 2 or more players. | On |
| **Classical music rounds** | Turns [classical music rounds](#-classical-music-rounds) on or off. They need 2 or more players. | On |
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
| Beethoven — classical works | The album year is that of the recording, not of the piece | Avoid classical music in normal playlists. For [classical music rounds](#-classical-music-rounds), correct the year with **REPORT SONG** |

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

The **+1 WILDCARD**, **NEXT TURN** and **REPORT SONG** buttons appear. The current player can:
1. Optionally click **+1 WILDCARD** if they (or someone else at the table) correctly named the song title **and** artist before the reveal.
2. Click **NEXT TURN** to pass to the next player.
3. Click **REPORT SONG** if something is wrong with the song (see [Reporting a song](#-reporting-a-song)).

### After a wrong reveal

A popup shows the song's title, artist and year. With 2 or more players it also announces who plays next.

- Click **NEXT TURN** to end the turn and draw the next song.
- Click **REPORT SONG** if something is wrong with the song (see [Reporting a song](#-reporting-a-song)).

![VinylVault Correct Card](images/correct_card_placement.png)

---

## 🚩 Reporting a song

Is the year wrong, or does a song not belong in the game? You can report it right after the reveal, whether your placement was right or wrong:

- **After a correct reveal:** click **REPORT SONG**.
- **After a wrong reveal:** click **REPORT SONG** in the popup.

![Report Pop-up window](images/report_song_popup.png)

Then choose what to do with the song:

| Action | What it does | Can the song appear again? |
|--------|--------------|----------------------------|
| **CORRECT YEAR** | Saves the year you type and marks the song as reviewed | ✅ Yes, from the next game, with the new year |
| **DELETE SONG** | Removes the song from your catalog | ❌ No |
| **REPORT FOR LATER** | Keeps the song but marks it as waiting for review | ⏸️ Not until it has been reviewed |

The year must be a 4-digit number between **1900** (**1600** for classical pieces) and the **current year**, and different from the one shown.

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

## 🎲 Events

With 2 or more players, **one event takes place after every full round**: each player takes a turn, then the event is played, then the first player starts the next round. The game picks one of these at random, with equal chances:

- ⚡ [Lightning rounds](#-lightning-rounds)
- 🎬 [Soundtrack rounds](#-soundtrack-rounds)
- 🎼 [Classical music rounds](#-classical-music-rounds)

You can turn each one off in **CONFIG**. An event that has no songs left is no longer picked. With all of them off or out of songs, the game goes on without events.

> 💡 Wildcards can't be earned or spent during an event.

---

## ⚡ Lightning rounds

All players guess the release year of the same song, and the **closest guess that isn't after the real year** wins the point.

![Lightning round pop-up window](images/lightning_round_starter.png)

1. A popup announces the round and shows the **guessing order**, which is random every time. Click **START**.
2. Click **PLAY** to hear the song. In order, each player types a year and confirms it. Two players can't guess the same year.
3. When everyone has guessed, click **SUBMIT** to reveal the song.

![Lightning round Player inputs](images/lightning_round_inputs.png)

![Lightning round result](images/lightning_round_result.png)

- 🟢 **At least one guess is the real year or earlier.** The closest of those guesses scores a point and the card joins that player's timeline. This can win them the game!
- 🔴 **Every guess is after the real year.** Nobody scores.

For example, if the song is from 1980 and the guesses are 1970, 1978 and 1981, the player who said 1978 wins. 1981 is closer, but it is after the real year.

Click **CONTINUE** to go on with the next player's turn.

If something is wrong with the song, click **REPORT SONG** before continuing (see [Reporting a song](#-reporting-a-song)). Nobody scores, and a new lightning round starts right away with another song.

---

## 🎬 Soundtrack rounds

Everyone hears a song from a film, TV series or video game and tries to **name where it is from**.

![Soundtrack round pop-up window](images/soundtrack_round_starter.png)

1. A popup announces the round. Click **START**, then **PLAY** to hear the song.
2. Anyone can shout an answer at any time. Nothing is typed: the table decides who is right.
3. Each player gets **one try**. A wrong answer puts you out for this round, and the others keep listening.
4. When someone has answered, or everyone gives up, click **REVEAL**. The album cover shows the answer, with the title, song, artist and year below it.
5. Under **Who got it?**, click the name of the player who got it, or **Nobody**, and click **CONTINUE**.

![Soundtrack round result](images/soundtrack_round_result.png)

The **first correct answer** scores a point, and the card joins that player's timeline in its right place, whatever its year. This can win them the game!

The year on the card is when the film, series or game came out, not when the song was recorded. For a series, it is the year it first aired. Some music was written for one film and made famous by another; the caption then names both, and either answer counts.

If something is wrong with the song, click **REPORT SONG** before continuing (see [Reporting a song](#-reporting-a-song)). Nobody scores and a new soundtrack round starts.

> 💡 The songs come from one playlist, set with `SOUNDTRACK_PLAYLIST_ID` in `.config/.env`. They don't appear in normal turns or lightning rounds, unless your catalog filter leaves only event songs.

---

## 🎼 Classical music rounds

One player hears a piece of classical music and has to **name its composer**. The player is picked at random, but nobody is picked twice until everyone has been picked once.

![Classical music round pop-up window](images/classical_round_starter.png)

1. A popup announces the event and the chosen player. Click **START**, then **PLAY** to hear the piece.
2. Only the chosen player may answer, out loud, and gets **one guess**.
3. Click **REVEAL** to see the composer, with the album cover, the piece, the performers and the year.
4. Click **GOT IT** if the answer was right, or **MISSED** if it wasn't.

![Classical music round question](images/classical_round_question.png)

![Classical music round result](images/classical_round_result.png)

- 🟢 **Got it.** The player scores a point, and the card joins their timeline in its right place. This can win them the game!
- 🔴 **Missed.** Nobody scores.

The year on the card is when the piece was composed or first performed, not when it was recorded.

If something is wrong with the piece, click **REPORT SONG** (see [Reporting a song](#-reporting-a-song)). Nobody scores and the same player gets another piece.

> 💡 The pieces come from one playlist, set with `CLASSICAL_PLAYLIST_ID` in `.config/.env`. Like soundtrack songs, they don't appear in normal turns or lightning rounds.

---

## 🔄 Full game flow

```mermaid
flowchart TD
    start(["START"]) -->|"each player gets a reference year"| ready["Timeline with one REF card<br/>score = 1"]
    ready -->|"NEW SONG"| drawn["Song card drawn, face down<br/>PLAY / PAUSE the song<br/>SKIP: use 1 wildcard for a new song"]
    drawn -->|"drag to timeline"| placed["Card placed<br/>drag again to move it<br/>PLAY / PAUSE and SKIP still work"]
    placed -->|"REVEAL"| check{"Does the year fit?"}

    check -->|"✅ correct"| right["Card stays in the timeline<br/>score + 1"]
    check -->|"❌ wrong"| wrong["Card is removed<br/>popup shows the song"]

    right --> win{"Points to win reached?"}
    win -->|"yes"| won(["🎉 Player wins!"])
    won -->|"PLAY AGAIN"| start
    win -->|"no"| options["Optional: +1 WILDCARD"]

    options -->|"NEXT TURN"| next["Next player's turn"]
    wrong -->|"NEXT TURN"| next
    next --> special{"Full round played?<br/>2+ players"}
    special -->|"no: new song"| drawn
    special -->|"yes"| pick{"Random event"}
    pick -->|"🎼 classical"| composer["One random player<br/>names the composer"]
    composer -->|"REVEAL"| answer["Composer shown<br/>GOT IT: card and score + 1<br/>MISSED: nobody scores"]
    answer --> lwin
    answer -->|"REPORT SONG: nobody scores"| composer
    pick -->|"🎬 soundtrack"| listen["Players name the film,<br/>series or game: one try each"]
    listen -->|"REVEAL"| cover["Album cover shown<br/>first correct answer:<br/>card and score + 1"]
    cover -->|"CONTINUE"| lwin
    cover -->|"REPORT SONG: nobody scores"| listen
    pick -->|"⚡ lightning"| guess["⚡ All players guess<br/>the year"]
    guess -->|"SUBMIT"| result["Song revealed<br/>closest guess not after the real year:<br/>card and score + 1"]
    result -->|"CONTINUE"| lwin{"Points to win reached?"}
    lwin -->|"yes"| won
    lwin -->|"no: new song"| drawn
    result -->|"REPORT SONG: nobody scores"| guess

    options -->|"REPORT SONG"| report["Correct year, delete<br/>or report for later<br/>card and its point are removed"]
    wrong -->|"REPORT SONG"| report
    report -->|"CONTINUE: same player, new song"| drawn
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
