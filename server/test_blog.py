import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import blog_setup

sys.path.insert(0, os.path.join(blog_setup.HERE, "..", "workers", "blog"))
import blog


class Blog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = os.path.join(self.tmp, "blog")
        with mock.patch.object(blog_setup, "HOME", os.path.join(self.tmp, "home")):
            blog_setup.setup(self.folder)
        env = mock.patch.dict(os.environ, {"BLOG_ROOT": self.folder, "WP_APP_PASSWORD": "test"})
        env.start()
        self.addCleanup(env.stop)

    def write(self, name, text):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_the_template_passes_its_own_checks(self):
        self.assertEqual(blog.check("hello-world"), [])

    def test_rules_are_reported(self):
        os.makedirs(os.path.join(self.folder, "posts", "bad"))
        self.write("posts/bad/post.en.md", "---\ntitle: A revolutionary post\nkeyword: apples\n---\nNothing here.\n")
        found = " | ".join(blog.check("bad"))
        for expected in ("excerpt", "first sentence", "## section", "too short", "external link", "revolutionary"):
            self.assertIn(expected, found)
        self.assertRaises(ValueError, blog.check, "../etc")

    def test_blocks_escape_html_and_unsafe_links(self):
        out = blog.blocks("[TOC]\n\n## A <b>\n\n<script>x</script> [bad](javascript:alert(1)) `<i>`\n\n```\n<pre>\n```\n")
        self.assertNotIn("<script>", out)
        self.assertNotIn("javascript:", out)
        self.assertIn('<code>&lt;i&gt;</code>', out)
        self.assertIn('<a href="#a-b">A &lt;b&gt;</a>', out)
        self.assertIn('id="a-b"', out)

    def test_rank_math_toc_and_headings_that_look_like_markup(self):
        out = blog.blocks('[TOC]\n\n## A --> "b"\n\n### C & D\n', "rank-math", "Contents")
        first = out.split("\n")[0]
        attrs = first[len("<!-- wp:rank-math/toc-block "):-len(" -->")]
        self.assertNotIn("--", attrs)
        data = json.loads(attrs)
        self.assertEqual([(h["level"], h["content"]) for h in data["headings"]], [(2, 'A --> "b"'), (3, "C & D")])
        self.assertIn('</a><ul><li class=""><a href="#c-d">', out)
        self.assertIn('<!-- wp:heading {"level":3,"anchor":"c-d"} -->', out)

    def test_a_hash_in_a_title_is_kept(self):
        os.makedirs(os.path.join(self.folder, "posts", "n"))
        self.write("posts/n/post.en.md", "---\ntitle: Part #3\nkeyword: x\n---\nx\n")
        self.assertEqual(blog.read("n", "en")[0]["title"], "Part #3")

    def test_only_drafts_are_created_or_updated(self):
        posts = []

        class WordPress(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                slug = parse_qs(urlsplit(self.path).query)["slug"][0]
                self.reply([p for p in posts if p["slug"] == slug])

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                tail = self.path.rsplit("/", 1)[1]
                if tail == "posts":
                    posts.append({"id": len(posts) + 1, "tags": [], **body})
                    return self.reply(posts[-1])
                post = posts[int(tail) - 1]
                post.update(body)
                self.reply(post)

        server = ThreadingHTTPServer(("127.0.0.1", 0), WordPress)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with open(os.path.join(self.folder, "blog.json"), encoding="utf-8") as f:
            conf = json.load(f)
        conf.update(site=f"http://127.0.0.1:{server.server_address[1]}")
        conf["languages"]["en"]["categories"] = [3]
        self.write("blog.json", json.dumps(conf))

        self.assertIn("dry run", blog.draft("hello-world", "en"))
        self.assertEqual(posts, [])
        blog.draft("hello-world", "en", yes=True)
        blog.draft("hello-world", "en", yes=True)
        blog.draft("hello-world", "ko", yes=True)
        self.assertEqual([(p["slug"], p["status"]) for p in posts],
                         [("hello-world", "draft"), ("hello-world-ko", "draft")])
        self.assertEqual(posts[0]["categories"], [3])
        posts[0]["status"] = "publish"
        self.assertRaises(ValueError, blog.draft, "hello-world", "en", True)

    def test_password_is_not_sent_without_https(self):
        self.assertRaises(ValueError, blog.request, {"site": "http://example.com", "username": "u"}, "GET", "/posts")

    def test_a_folder_with_other_files_is_not_touched(self):
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        open(os.path.join(other, "notes.txt"), "w").close()
        self.assertRaises(ValueError, blog_setup.setup, other)
        self.assertEqual(os.listdir(other), ["notes.txt"])


if __name__ == "__main__":
    unittest.main()
