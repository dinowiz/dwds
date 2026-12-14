"""Offline Tk checks for catalog navigation. Run with installed Python."""
import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest.mock import patch

import deezer_tab as dz
import theme


class NavigationTest(unittest.TestCase):
    def setUp(self):
        root = self.root = tk.Tk()
        root.attributes("-alpha", 0)
        root.geometry("720x520")
        self.addCleanup(root.destroy)
        theme.style(root, ttk.Style(root), theme.palette("light", "#0f766e"))
        for method in ("check_account", "refresh_index", "show_art", "art_worker"):
            self.enterContext(patch.object(dz.DeezerTab, method))
        self.api = self.enterContext(patch.object(dz, "api"))
        self.book = ttk.Notebook(root)
        self.book.pack(fill="both", expand=True)
        self.tab = dz.DeezerTab(self.book, settings={"deezer_grid": False}, player_parent=root)
        self.book.add(self.tab, text="Deezer")
        self.other = ttk.Frame(self.book)
        self.book.add(self.other, text="Other")
        self.table = self.tab.table
        self.tab.query.insert(0, "Example")
        root.update()

    def tearDown(self):
        for job in self.root.tk.call("after", "info"):
            self.root.tk.call("after", "cancel", job)

    def wait(self):
        deadline = time.monotonic() + 3
        while self.tab.submit.instate(["disabled"]):
            self.assertLess(time.monotonic(), deadline)
            self.root.update()
            time.sleep(0.01)
        self.root.update()

    def click(self, row, column):
        x, y, _, _ = self.table.bbox(row, column)
        for event in ("<Button-1>", "<ButtonRelease-1>"):
            self.table.event_generate(event, x=int(x) + 12, y=int(y) + 10)
        self.wait()

    def test_artist_album_and_back(self):
        artist = {"id": 1, "name": "Example"}
        albums = [{"id": i, "title": f"Record {i}"} for i in range(2, 32)]
        tracks = [{"id": i, "title": f"Song {i}", "artist": artist} for i in (99, 100)]
        self.api.side_effect = [{"data": [artist]}, {"data": albums, "next": "next"},
                                {"data": tracks}, {"data": []}]
        self.tab.category.set("Artists")
        self.tab.search()
        self.wait()
        self.click(self.table.get_children()[0], "title")
        self.assertEqual(self.api.call_args.args[0], "artist/1/albums?limit=100&index=0")
        self.table.yview_moveto(0.5)
        self.root.update()
        scroll = self.table.yview()
        row = self.table.get_children()[16]
        self.click(row, "title")
        self.assertEqual(self.api.call_args.args[0], "album/18/tracks?limit=100&index=0")
        self.assertEqual(self.tab.card_artist["text"], "Example")
        self.tab.select_shown()
        self.tab.card_artist.invoke()
        self.wait()
        self.assertEqual(self.api.call_count, 3)
        self.tab.restore()
        self.assertEqual(len(self.table.selection()), 2)
        self.tab.restore()
        self.assertEqual(self.table.selection(), (row,))
        self.assertEqual(self.table.yview(), scroll)
        self.tab.more.invoke()
        self.wait()
        self.assertEqual(self.api.call_args.args[0], "artist/1/albums?limit=100&index=30")
        self.tab.restore()
        self.assertEqual(self.tab.selected_link(), "https://www.deezer.com/artist/1")

    def test_track_links_and_retry(self):
        track = {"id": 3, "title": "Song", "artist": {"id": 1, "name": "Example"},
                 "album": {"id": 2, "title": "Record"}}
        self.api.side_effect = [{"data": [track]}, OSError(), {"data": [track]}, {"data": []}]
        self.tab.search()
        self.wait()
        row = self.table.get_children()[0]
        self.click(row, "album")
        self.assertEqual(self.tab.more["text"], "Retry")
        self.tab.more.invoke()
        self.wait()
        assert self.tab.collection is not None
        self.assertEqual(self.tab.collection.entry.identifier, 2)
        self.tab.restore()
        self.click(row, "artist")
        assert self.tab.collection is not None
        self.assertEqual(self.tab.collection.entry.identifier, 1)
        self.assertFalse(self.tab.selection_tools.winfo_ismapped())


    def test_artist_filters_grid_and_forward(self):
        artist = {"id": 1, "name": "Example"}
        releases = [{"id": i, "title": f"Record {i}", "record_type": ("album", "single", "ep")[i % 3]}
                    for i in range(1, 61)]
        track = {"id": 88, "title": "Song", "artist": artist, "album": releases[0]}
        self.api.side_effect = [{"data": [artist]}, {"data": releases}, {"data": [track]}, {"data": [track]}]
        self.tab.grid_mode = True
        self.tab.repeat_search("Artists", "Example")
        self.wait()
        self.click(self.table.get_children()[0], "title")
        grid = self.tab.grid_view
        self.assertTrue(grid.winfo_ismapped())
        self.assertLess(len(grid.images), len(releases))
        for section in ("Albums", "Singles", "EPs", "Top tracks", "EPs"):
            self.tab.sections.set(section)
            self.tab.change_section()
            self.wait()
            if section == "Top tracks":
                self.assertIn("/top?", self.api.call_args.args[0])
                self.assertFalse(grid.winfo_ismapped())
            else:
                self.assertEqual(len(grid.row_ids), 20)
                self.assertEqual(self.tab.rows[grid.row_ids[0]].record_type, section.lower()[:-1])
        grid.canvas.yview_moveto(0.45)
        self.root.update()
        scroll = grid.canvas.yview()
        grid.canvas.event_generate("<Button-1>", x=60, y=36)
        self.wait()
        self.assertIn("/tracks?", self.api.call_args.args[0])
        self.tab.restore()
        self.root.update()
        self.assertEqual(self.tab.section, "EPs")
        self.assertAlmostEqual(grid.canvas.yview()[0], scroll[0], places=2)
        self.tab.forward.invoke()
        self.root.update()
        self.assertEqual(self.table.set(self.table.get_children()[0], "title"), "Song")
        self.assertEqual(self.api.call_count, 4)
        self.tab.restore()
        self.tab.toggle_grid()
        self.root.update()
        self.assertTrue(self.table.winfo_ismapped())
        self.assertEqual(len(self.table.selection()), 1)

    def test_recent_and_player_across_tabs(self):
        tracks = [{"id": i, "title": f"Song {i}", "preview": "example"} for i in (1, 2)]
        self.api.return_value = {"data": tracks}
        self.tab.repeat_search("Tracks", "Some songs")
        self.wait()
        self.tab.recent_menu.invoke(0)
        self.wait()
        self.assertEqual(self.tab.searches, [["Tracks", "Some songs"]])
        self.tab.clear_recent()
        self.assertFalse(self.tab.searches)
        self.table.selection_set(self.table.get_children()[0])
        with patch.object(dz.preview, "fetch", side_effect=OSError("offline")):
            self.tab.toggle_preview()
            self.book.select(self.other)
            self.root.update_idletasks()
            self.assertTrue(self.tab.player_bar.winfo_ismapped())
            self.tab.next_clip.invoke()
            self.assertIn("Song 2", self.tab.player_title["text"])
            self.tab.previous_clip.invoke()
            self.assertIn("Song 1", self.tab.player_title["text"])
            self.tab.stop_preview()
            self.assertFalse(self.tab.player_bar.winfo_manager())
