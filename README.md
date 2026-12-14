# DWiz Download Studio (DWDS)

A Windows app for downloading music and video with [yt-dlp](https://github.com/yt-dlp/yt-dlp), plus a Deezer page powered by [GoFi](https://github.com/d-fi/GoFi). Presets, a queue, nightly syncs, a tray icon and a mini mode are included.

### Download

1. Download the Windows ZIP from the [latest release](https://github.com/dinowiz/dwds/releases/latest) and extract it anywhere (a USB drive works too).
2. Double-click **DWDS.exe**. Windows SmartScreen may warn about an unrecognised app the first time: choose **More info › Run anyway**.
3. On first start, open **Tools** and choose **Update both** to install yt-dlp and FFmpeg. They come from their official releases and are checked against their published checksums. **Install or update Deno** adds full YouTube support.

### Updating DWDS

**From v1.1.0 or earlier**, quit DWDS, including its tray icon. Download and extract the Windows ZIP. Copy the contents of its DWDS folder over your current app folder. This first manual upgrade adds the in-app installer.

**From v1.1.1 onward**, open **Tools → Check for updates**. Choose **View release** to read the changes. Save your edits and wait for downloads to finish, then choose **Install & restart**. DWDS verifies the Windows ZIP against the SHA-256 published by GitHub, backs up the app and bundled Python, and restarts. It leaves your settings, presets, queue, sign-in, installed tools and media in place.

If installation fails or the new version cannot open its window within 60 seconds, DWDS attempts to restore and reopen the previous version. If you want to undo a successful update later, use **Tools → Roll back** and confirm. Rollback changes the app version and keeps your current data.

App backups stay in `.dwds-updates` inside the DWDS folder. Keep that folder for rollback. For manual recovery after an interruption, close DWDS and copy the contents of the appropriate backup’s `previous` folder into the app folder. Use **Back up everything** separately for your personal settings and presets.

### Build from source

For a new release, set `DWDS_VERSION` in `updates.py` to the Git tag and keep the module list in `app_update.py` current. Publish the Windows package as `DWDS-vX.Y.Z-win64.zip` with a single `DWDS/` folder containing the launcher, runtime, app modules and assets. Exclude personal files, tests and downloader tools.

1. Install [Python 3](https://www.python.org/downloads/windows/) for Windows (with Tk, the default).
2. Clone or download this repository.
3. From the folder, run `py -3 build\build.py`. It copies Python into `runtime\`, builds `DWDS.exe`, and downloads yt-dlp, FFmpeg and Deno into `bin\`, checking each against its release checksum.
4. Double-click **DWDS.exe**.

The Deezer page installs GoFi into `bin\` the first time you download, and needs your own Deezer ARL (see [Deezer](#deezer)).

The folder is portable. It holds its own Python runtime (`runtime\`), the tools (`bin\`), and all of its data. To move it or make a backup, copy the whole folder. Your data files (below) and your Deezer sign-in are kept out of git by `.gitignore`.

| Path | What it holds |
| --- | --- |
| `presets.json` | Saved presets |
| `queue.json` | Queue run order, kept between sessions |
| `settings.json` | Theme, accent, text size, download and tray options, nightly sync time, last update check |
| `quick-archive.txt` | Items Quick download has fetched, used by *Skip links downloaded before* |
| `status.json` | Each preset's last run: when, new files, failures |
| `recent.json` | Files added by the last finished run (What's new) |
| `history.json` | Recent one-off links, with the format and playlist items used |
| `logs\` | One timestamped log per download, queue run, nightly sync or tool update |
| `bin\deno.exe` | Optional JavaScript runtime yt-dlp uses for full YouTube support (Tools › Install or update Deno) |
| `build\` | Rebuilds `runtime\`, `icon.ico` and the launcher, and downloads any tools missing from `bin\` (yt-dlp, FFmpeg, Deno): `py -3 build\build.py` with an installed Python |

## Quick download

For one-off links, no preset needed. Paste one or more links (one per line), or drag them from a browser onto the DWDS window (anywhere in it), choose where to save them and a format:

- **Audio:** MP3 320 kbps, or original quality (no re-encode).
- **Video (MP4):** best quality, up to 1080p, or up to 720p.

**Search…** (or Ctrl+F) searches YouTube or SoundCloud and shows results with covers. Double-click a result, or select several and choose **Add to links**.

**Tidy up** options: **Clean up titles** removes "(Official Video)", "[Lyrics]", "(HD)" and similar from the title tag and splits "Artist - Song" into separate artist and title tags. **Even out loudness** levels MP3s to the same volume (MP3 320 only). **Skip non-music parts** cuts intros and talking that SponsorBlock users have marked in music videos. Playlist downloads set the album tag to the playlist name.

Before a download starts, DWDS checks the drive has room for the estimated size and asks first if it doesn't.

**Whole playlist** downloads every item into a folder named after the playlist. When it's off, only the linked item is downloaded, even if the link points into a playlist. **Skip links downloaded before** (off by default) makes Quick download remember everything it fetches and skip it next time, even if the file was moved or renamed. Settings › Downloads › **Forget links Quick download skips…** clears that list.

- **Download** runs a single link straight away. Several links run as a queue, ahead of anything already waiting there.
- **Add to queue** lines the links up for later.
- **Save as preset…** turns a single link into a preset.

Under the links, DWDS shows what each one is before you download: a small cover image, the title, uploader, length and roughly how big the file will be in the chosen format. For a playlist it shows the name and number of items; once you've opened the picker it adds an estimated total for audio formats. Previews use the browser chosen under **Browser cookies**, so private or members-only links can show a title too. If a link still can't be previewed (or isn't a media page), it says so; the download may still work.

**Choose playlist items…** becomes available once a playlist link is previewed. It lists every item with its length. Click a row to tick or untick it, Shift-click to tick or untick a range, and use **Search** to find items by title. **Select all** and **Select none** act on the items currently shown. Then choose **Use selection**. Only those are downloaded, into the playlist's folder, and the preview shows how many you chose. Ticking everything means the whole playlist.

**Recent links** lists the last 100 one-off links (with a search box) with their title, format and whether they worked (failures show in red). **Download again** puts the selected link back in the box with the same format, playlist setting and chosen items, and **Save as preset…** turns it into a preset.

**Auto-paste copied links** (off by default) adds each new http(s) link you copy to the Links box when you switch back to DWDS.

## Deezer

Pages are listed in the sidebar on the left (Ctrl+1 … 6). Deezer is the first page. When you're signed in to Deezer, your profile picture, name and plan (Free, Premium or HiFi) show at the bottom of the sidebar, on the Deezer page's search bar, and on Settings. Click any of them to open Deezer sign-in. An expired sign-in shows there in orange.

The Deezer page shows cover art for every result. Songs you already have are dimmed and marked **✓**. Opening an album or playlist shows its cover, how many songs you have, and how many are missing. The save options fold into one summary line; choose **Change…** to edit them. The preview player stays visible across all six pages while playing. **Previous** and **Next** follow the list you started from, even after you navigate elsewhere. Pause, resume or close the player on any page.

Open **Deezer**, the first tab (Ctrl+1), enter a title or name, choose **Tracks**, **Albums**, **Artists**, or **Playlists**, and press Enter or click **Search**. Search shows up to 25 matches and requires no sign-in. Click an artist to see their releases, then click an album for its tracks. Click the artist under an album title to browse their other releases. Track searches and playlists also link directly to artists and albums. **More albums** or **More tracks** loads the next page.

Artist pages open on **All releases**. Choose **Top tracks**, **Albums**, **Singles** or **EPs**. Release filters apply to the pages loaded so far. Use **More albums** to include more. The album grid opens a record with one click. Click the artist name below a search result to see their releases. Ctrl-click a cover to select it without opening. Use the arrow keys to move and Enter to open. **List view** and **Grid view** switch layouts and remember your preference.

**← Back**, Backspace, Esc or Alt+Left in the results goes back one page at a time, keeping loaded rows, scroll position and selection. **Forward →** or Alt+Right retraces those pages. A new search starts fresh. **Recent** remembers the last 12 searches with their categories on this computer. Choose **Clear recent searches** to remove them.

In list view, click a cover to select without opening, or Ctrl-click and Shift-click to select tracks. Enter opens the selected item. Alt+A opens its artist and Alt+L its album when available. Double-click a track title to preview it.

**Open on Deezer** and **Copy link** work in either view. **▶ Preview** (or Space in the list) plays a 30-second clip of the selected track. For an album or playlist it plays the first track, and for an artist their top track. Press it again, or Space, to stop. Clips play through Windows itself, so no extra tools are needed.

Select a track, album, artist, or playlist and choose **Download**. In an album or playlist track list, Ctrl-click individual songs or Shift-click a range, then choose the **Download** button showing the track count. Use **All** or **Clear** to change a group at once. **More tracks** keeps your current selection.

Below the results, **Save to** sets the folder (remembered, like Quick download), **Quality** picks MP3 320, FLAC, or MP3 128 (GoFi falls back to a lower quality when needed), and **Files** picks the naming:

- **deemix style**: the default, matching deemix's usual templates. Singles are saved as `Artist - Title` in the main folder. Albums go in an `Artist - Album` folder, with CD subfolders for multi-disc releases, as `Title` files without track numbers. Playlists go in a folder named after the playlist, as `Artist - Title` files.
- **Album/playlist folder • Artist - Title**: Singles go straight into the folder. Albums and playlists get their own subfolder. Tracks picked from an album or playlist go into that same subfolder.
- **No folders • Artist - Title**: everything goes in one folder, like a SoundCloud preset.
- **Library • Artist / Album / 01 Title**: numbered tracks in artist and album folders, with a `cover.jpg` next to them.

A **✓** in the results marks songs you already have in the Save to folder, using the same check as the skip option. Inside an album or playlist, the status line says how many you have, and **Select missing** selects only the rest. The line under the options shows what your Deezer account can download. Free accounts only get 128 kbps from Deezer, whatever quality you pick, and the "Done" line says when songs came in lower than chosen. **Only keep the chosen quality** skips those songs instead of saving them at a lower quality.

Files are tagged by GoFi, with 1000 px cover art embedded (1400 px for FLAC). **Skip songs I already have** keeps a `downloaded.txt` in the destination folder, in the same `site id` format as yt-dlp archives (`deezer 3135556`). Before each run, DWDS lists the tracks and also looks through everything in the destination folder for songs you already have, even under another folder or name. It matches `Artist - Title` files anywhere and `Title` files inside an `Artist - Album` folder or its CD folder, ignoring case, punctuation, and `(feat. …)`. The log shows each match with its location, matches are added to `downloaded.txt`, and only the rest are fetched. Tracks are recorded only after a run that finishes without errors. GoFi's output appears in the Activity log and is saved to `logs` as a `deezer` run. New files show under **What's new**, and **Stop** cancels the download in progress. DWDS rewrites `bin\d-fi.config.json` before each run, so change these options in the tab rather than editing that file.

On first use DWDS installs the Windows GoFi downloader in `bin` after checking its release checksum. For one-time use, enter your ARL at the download prompt. To reuse it after restarting, open **Settings → Deezer sign-in** (also available from the Deezer tab), paste the ARL, and choose **Test and save**. **Test sign-in** checks the pasted value, or the active sign-in if the field is empty. **Forget saved ARL** removes the saved copy. Windows protects the saved credential for your account on this PC and DWDS excludes it from backups. Downloads use the saved ARL first, then `DEEZER_ARL`, then a session-only ARL. A confirmed invalid or expired saved ARL is removed. A network error leaves it available for retry. Downloads run one selection at a time. [GoFi documentation](https://github.com/d-fi/GoFi)

## Presets

Choose a preset or **New preset**, paste a media URL and choose a destination. Then pick a format or edit the yt-dlp options directly.

- **Formats:** MP3 320/160 kbps, MP3 V0, **Original audio** (keeps the site's audio stream without re-encoding, so no quality loss and smaller files), and best video + audio.
- **Browser cookies** sign yt-dlp in as you. Use it for private, members-only or age-restricted media. Firefox is the most reliable. Chrome and Edge usually need to be closed first.
- **Fast sync** adds `--break-on-existing`, which stops at the first track that's already in the archive. Use it on newest-first pages such as SoundCloud likes and tracks. Don't use it on YouTube playlists, where new videos are usually added at the end.
- **Speed limit** (for example `500K`) caps this preset's downloads and overrides the limit in Settings. Leave it empty to use Settings.
- **Square cover art** crops embedded thumbnails (for example 16:9 YouTube covers) to a centred square.
- **Tags and audio:** **Clean up titles** and **Even out loudness (MP3)** work as on Quick download. **Album = playlist name** sets the album tag. **Skip non-music parts** uses SponsorBlock.
- **Library:** **Keep a playlist file** writes `<preset>.m3u8` in the folder after each run (newest first, with relative paths, so it works on a phone or another PC). **Group** (for example "SoundCloud" or "Albums") lets the Queue tab sync just that group. **Nightly sync** chooses whether the nightly sync runs the preset every night, only on Sundays, or not at all.
- **Duplicate** copies the preset under a new name. **Repair missing files** checks the whole list for missing or empty media, including archived items.
- Preset, Quick download, queue and nightly yt-dlp runs automatically check for zero-byte media. When an empty file matches a selected item, DWDS downloads a replacement, checks it with ffprobe, and replaces the empty file. This also works with Fast sync. Each destination keeps a small `.dwds-media.sqlite3` file to match future repairs by source ID. For older downloads DWDS can match a unique output filename. An empty file with no identifiable source stays in place.
- Under the buttons: when the preset last ran, how many new files it got, and how big its folder is.
- **Destination** can leave out the drive letter (`\Music\…`), which means the drive DWDS is on, or be relative to the DWDS folder. Settings › **Make preset folders portable…** does this for every preset on the DWDS drive.
- **Delete** removes the selected preset. Downloaded files are not touched. **Save preset** asks before replacing a preset that has the same name. When the link is new or changed, Save preset first checks that it opens; if it doesn't (a typo, or a private or removed page), it asks before saving and selects the link so you can fix it.
- **Preview command** shows the working folder and the download arguments. While a download runs, the app adds `--progress-template` and `--print-to-file` so it can report progress and new files.

**Hide activity** folds away the log while keeping progress visible. **Show activity** brings it back. DWDS remembers this choice.

The progress bar shows overall playlist progress, the current track, its speed and the time left. **Pause** (Ctrl+P) freezes a download, including FFmpeg, and **Resume** carries on where it stopped. When items fail, DWDS tries once more after 15 seconds; only what's still missing is fetched again. Items a site has taken down for good (removed, private, blocked by copyright, DRM-protected) show as *Skipped* and are counted as "no longer available" instead of failures, so a playlist with a few dead videos still shows ✓. A destination on a drive that isn't plugged in gives a clear message instead of an error code. Every 0.1 s progress line is left out of the log. Tracks already in the archive are counted, not listed. The activity log is colour-coded (errors, warnings, saved files, hints). **Errors only** hides everything else. Click a saved file's line to show it in its folder, or a **Done** line to open the folder. Each run ends with a summary like `3 new, 120 already downloaded, 1 failed`, plus a hint when an error has a known fix (update yt-dlp or set browser cookies).

YouTube presets and Quick downloads use yt-dlp's `-t sleep` pacing by default. The bundled version waits 0.75 seconds between extraction requests and 10–20 seconds before each download. The queue runs one YouTube entry at a time. If YouTube reports a rate limit, DWDS stops that download, keeps the files already saved, and shows when to try again. Other YouTube downloads get the same one-hour cooldown, including after an app restart. After the cooldown, rerun the preset or use **Retry failed** in the queue. For a Fast sync preset, select **Full check (ignore Fast sync)** in the queue so it reaches the unfinished items.

**What's new** lists the files added by the last finished download, queue or nightly sync. Use **Show** to see what one preset added on its last run instead. Double-click a file to play it, or use **Show in folder**.

On the **Presets** tab, **Choose items…** (next to Media URL) opens the same picker for a preset's playlist. It sets the preset to download only those items (`--playlist-items`); choose **Save preset** to keep the change. Ticking everything removes the limit.

## Queue

Select presets with Ctrl or Shift, choose **Add selected**, arrange the order (drag rows, or use Move up/down) and choose **Run queue**. **Sync** queues every saved preset, or just one group chosen in the list next to it, and starts it. Each preset shows ✓ or ✗ and when it last ran, and ⚠ when it has failed 3 or more runs in a row (usually a dead link or an unplugged drive). Double-click a ⚠ preset to open it with its link selected, ready to paste a new one; the Presets tab shows a **Fix link…** button for it too. Settings › Downloads › **Queue runs** lets 2 or 3 entries download at once; their log lines are labelled with the entry's name. When a run finishes, **Retry failed** puts the presets that had errors back into the queue. Already-downloaded tracks are skipped through the archive.

Each entry uses its settings from when it was added. **Full check (ignore Fast sync)** makes this run go through every item, which catches tracks Fast sync could skip, such as gaps left by an interrupted sync. **Stop queue** puts the current entry back at the front. One-off links show as `One-off • site/path`. The **Last run** table lists each item's new files, files already downloaded, and result. The queue is saved, so it survives restarts.

If the window isn't in focus when a download or queue finishes, a Windows notification appears. Clicking it opens the folder the files went to.

## Tools

- **DWDS updates.** Tools shows the installed app version and checks GitHub for a stable Windows release once a day. A dot on Tools indicates an available update. [Install or roll back DWDS](#updating-dwds) when you're ready.
- **Downloader updates.** Shows installed versions and updates yt-dlp, FFmpeg/ffprobe, or both. **Install or update Deno** adds the JavaScript runtime yt-dlp needs to get every YouTube format; DWDS uses it automatically when it's in `bin\`. Downloads are checked against the release SHA-256 digests and version-tested before they replace anything in `bin\`. FFmpeg comes from the BtbN win64 GPL build. Once a day the app checks for a new yt-dlp release; when there is one, the Tools tab shows a dot. The daily update check also looks for new Deno releases.
- **Nightly sync.** Adds a Windows Task Scheduler entry that runs `DWDS.exe --sync-all` every day at the chosen time, while you're signed in. It runs the presets set to sync that night, retries failures once, writes a `sync` log and shows a notification. On Sundays it ignores Fast sync and checks every preset in full, and also runs presets set to *Sundays only*. If the app is open at that time, the open window runs the sync instead (it's skipped if a download is already running). After moving the folder, choose **Turn on** again so the task points at the new location.

## Mini mode

**Mini** in the header swaps the window for a small always-on-top panel showing the status, progress, Pause and Stop. **Expand** or closing the panel brings the full window back.

## Settings

**Appearance** has Light, Dark or Match Windows mode and seven accent colours, or **Custom…** for any colour. The header, title bar (Windows 11), buttons, tabs, progress bar and highlights follow the accent. The moon/sun button in the header switches between light and dark.

**Text size** (Normal, Large, Larger) applies after a restart.

**Downloads:** **Queue runs** 1, 2 or 3 at a time. **Speed limit** caps each download (for example `2M` or `500K`). **Faster downloads** fetches several pieces of a file at once. **Try failed items once more** is the automatic retry. **If a file already exists** chooses whether a download whose file is already in the folder is skipped (the default) or replaced with a fresh copy. It applies to presets, Quick download and the nightly sync. Archived items are skipped unless an empty output needs repair. **Repair missing files** keeps existing nonempty files.

**Windows:**
- **Keep running in the tray when closed** puts a DWDS icon in the notification area. Click it to open the window; right-click for Sync all presets, Download copied link and Quit.
- **Start with Windows** starts DWDS hidden in the tray when you sign in.
- **Set up browser button…** copies a bookmarklet. Add it as a bookmark in your browser; clicking it on any page sends that page to DWDS (opening it if needed). Only one DWDS window runs at a time: opening DWDS again brings the existing window to the front.

**Presets and backup:** **Export presets…** and **Import presets…** copy presets to another DWDS folder or computer. If an imported preset has the same name as one of yours, you choose whether it replaces yours. **Back up everything…** saves presets, settings, queue, recent links and preset status in one .zip; **Restore…** brings them back.

**Keyboard shortcuts:** Ctrl+Enter starts the download on the current tab, Ctrl+V (outside a text box) adds copied links, Ctrl+L jumps to the Links box, Ctrl+F focuses Deezer search on its tab or opens Quick search elsewhere, Ctrl+P pauses or resumes, Ctrl+1 … 6 switch tabs.

## License

DWDS is released under the [MIT License](LICENSE). yt-dlp, FFmpeg, Deno and GoFi are separate projects with their own licenses. DWDS downloads them from their official releases and doesn't bundle them. Use the Deezer page only with your own account and in line with Deezer's terms and the law where you live.
