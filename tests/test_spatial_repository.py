"""Exercise real Git plumbing against throwaway repositories only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from spatial.repository import GitRepository, validate_file_id


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "-q", "-b", "main")
        self.store = GitRepository(self.root)

    def git(self, *args, data=b""):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@localhost",
             "-c", "core.autocrlf=false", *args],
            cwd=self.root, input=data, capture_output=True, check=True, env=env
        ).stdout.strip().decode()

    def commit(self, files):
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.git("add", "--", *files)
        self.git("commit", "-qm", "initial")
        return self.git("rev-parse", "HEAD")

    def test_transfer_keeps_index_checkout_and_immutable_versions(self):
        source = "Source/Cube.blend"
        head = self.commit({source: b"old"})
        (self.root / source).write_bytes(b"staged")
        self.git("add", source)
        (self.root / source).write_bytes(b"unsaved")
        before = self.git("write-tree")
        other = self.store.write("Exports/Cube.obj", b"obj", None)
        self.assertEqual(self.store.read(source, head), b"old")
        self.assertEqual(self.store.read("Exports/Cube.obj", other), b"obj")
        saved = self.store.write(source, b"bytes\x00\r\n", head)
        self.store.write("Exports/Cube.obj", b"new", other)
        reopened = GitRepository(self.root)
        latest = reopened.write(source, b"final", saved)
        self.assertEqual(reopened.read(source, saved), b"bytes\x00\r\n")
        self.assertEqual(reopened.read(source, latest), b"final")
        for stale in (None, head, saved):
            with self.assertRaises(ValueError):
                self.store.write(source, b"stale", stale)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("write-tree"), before)
        self.assertEqual((self.root / source).read_bytes(), b"unsaved")
        self.assertFalse((self.root / "Exports").exists())

    def test_reachable_history_and_legacy_refs_without_head(self):
        old = self.commit({"Source/素材.txt": b"old"})
        new = self.commit({"Source/素材.txt": b"new"})
        self.assertEqual(self.store.read("Source/素材.txt", old), b"old")
        with self.assertRaises(ValueError):
            self.store.write("Source/素材.txt", b"clobber", old)
        for ref in ("refs/heads/studio-versions", "refs/studio/sources/" + new, "refs/studio/edits/T-01"):
            self.git("update-ref", ref, new)
            self.git("update-ref", "-d", "refs/heads/main")
            self.assertEqual(self.store.read("Source/素材.txt", old), b"old")
            self.git("update-ref", "-d", ref)
            self.assertFalse(self.store.exists("Source/素材.txt", new))

    def test_rejects_paths_links_and_unpublished_commits(self):
        head = self.commit({"tracked": b"yes", "studio.local.json": b"secret"})
        self.assertRaises(ValueError, self.store.write, "tracked", b"x", None)
        unknown = self.git("commit-tree", self.git("write-tree"), "-m", "private")
        for version in (None, "HEAD", head[:12], head + ":tracked", unknown, head + "\n"):
            with self.assertRaises(ValueError) as error:
                self.store.read("tracked", version)
            self.assertNotIn(str(self.root), str(error.exception))
        for name in (None, "", ".", ".git/objects", ".env", "project.json", "x/Plan.json", "studio.local.json",
                     "/tmp/name", "C:/file", "..\\file", "x/../file", "x//file", "x/./file", "x/", "x\nf",
                     "x/CON.txt", "x/PRN", "a:stream", ".Git/HEAD", "x. ", "x/*", "secret.key", "x/aux"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_file_id(name)
        oid = self.git("hash-object", "-w", "--stdin", data=b"tracked")
        self.git("update-index", "--add", "--cacheinfo", f"120000,{oid},link")
        self.git("commit", "-qm", "link")
        self.assertRaises(ValueError, self.store.read, "link", self.git("rev-parse", "HEAD"))
        with patch.dict(os.environ, GIT_DIR="wrong", GIT_WORK_TREE="wrong", GIT_INDEX_FILE="wrong"):
            self.assertEqual(self.store.read("tracked", head), b"yes")

    def test_lfs_integrity_limits_and_no_pointer_injection(self):
        name = "Source/scene.blend"
        initial = self.commit({".gitattributes": b"*.blend filter=lfs -text\n"})
        saved = self.store.write(name, b"scene", None)
        digest = hashlib.sha256(b"scene").hexdigest()
        pointer = self.git("show", saved + ":" + name)
        self.assertIn("oid sha256:" + digest, pointer)
        self.assertEqual(self.store.read(name, saved), b"scene")
        self.assertFalse(self.store.exists(name, initial))
        self.assertRaises(ValueError, self.store.write, "other", pointer.encode(), None)
        limited = GitRepository(self.root, max_bytes=3)
        self.assertEqual(limited.size(name, saved), 5)
        self.assertRaises(ValueError, limited.read, name, saved)
        self.assertRaises(ValueError, limited.write, name, b"oversized", saved)
        media = self.root / ".git/lfs/objects" / digest[:2] / digest[2:4] / digest
        media.write_bytes(b"wrong")
        self.assertRaises(ValueError, self.store.read, name, saved)
        media.unlink()
        self.assertFalse(self.store.exists(name, saved))

    def test_no_file_directory_replacement_or_case_alias(self):
        head = self.commit({"src/image": b"preexisting"})
        first = self.store.write("Exports/Cube.obj", b"cube", None)
        for alias in ("Exports/Cube.obj/other", "Exports", "exports/Cube.obj", "src/image/new", "SRC/other"):
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                self.store.write(alias, b"clobber", None)
        self.assertEqual(self.git("rev-parse", "studio-deliveries"), first)
        self.assertEqual(self.store.read("src/image", head), b"preexisting")

    def test_concurrent_publication_and_conflicts(self):
        # Independent git processes must never drop an unrelated delivery.
        def publish(name):
            try:
                return GitRepository(self.root).write(name, name.encode(), None)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(publish, ("one", "two")))
            self.assertTrue(all(ids), ids)
            tip = self.git("rev-parse", "studio-deliveries")
            for name in ("one", "two"):
                self.assertEqual(self.store.read(name, tip), name.encode())
            results = list(pool.map(publish, ("same", "same")))
            self.assertEqual(results.count(None), 1)


if __name__ == "__main__":
    unittest.main()
