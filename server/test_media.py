import json
import os
import tempfile
import unittest
from unittest import mock

import media_setup


class MediaSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        patcher = mock.patch.object(media_setup, "HOME", os.path.join(self.tmp, "home"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_template_then_other_settings_are_kept(self):
        first = os.path.join(self.tmp, "channel")
        media_setup.setup(first)
        self.assertTrue(os.path.isfile(os.path.join(first, "videos", "shorts", "E01-1", "episode.json")))
        path = os.path.join(media_setup.HOME, "media.json")
        with open(path) as f:
            data = json.load(f)
        with open(path, "w") as f:
            json.dump({**data, "name": "Mine"}, f)
        media_setup.setup(first)
        with open(path) as f:
            self.assertEqual(json.load(f), {"root": first, "name": "Mine"})

    def test_a_folder_with_other_files_is_not_touched(self):
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        open(os.path.join(other, "notes.txt"), "w").close()
        with self.assertRaises(ValueError):
            media_setup.setup(other)
        self.assertEqual(os.listdir(other), ["notes.txt"])

    def test_every_worker_file_compiles(self):
        folder = os.path.join(media_setup.HERE, "..", "workers", "media")
        for name in os.listdir(folder):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    compile(f.read(), name, "exec")             # the server runs these with other Pythons


if __name__ == "__main__":
    unittest.main()
