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

    def linked(self, relative=False):
        slot = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "candidate tree"
        self.git("-c", "worktree.useRelativePaths=" + str(relative).lower(),
                 "worktree", "add", "-q", "--detach", str(slot))
        return slot

    @staticmethod
    def replace_metadata(file, value):
        # Git for Windows hides .git. Open the existing fixture without CREATE_ALWAYS.
        with file.open("r+b") as f:
            f.write(value)
            f.truncate()

    def test_linked_head_shared_delivery_refs_and_lfs(self):
        base = self.commit({".gitattributes": b"*.umap filter=lfs -text\n", "source": b"old"})
        linked = self.linked()
        repo = GitRepository(linked)
        delivery = repo.write("source", b"candidate", base)
        level = self.store.write("map.umap", b"actual map bytes", None)
        (linked / "source").write_bytes(b"candidate")
        self.git("-C", str(linked), "commit", "-qam", "mounted")
        head = self.git("-C", str(linked), "rev-parse", "HEAD")
        with patch.dict(os.environ, GIT_DIR="wrong", GIT_WORK_TREE="wrong", GIT_COMMON_DIR="wrong"):
            self.assertEqual(repo.root, linked)
            self.assertEqual(repo.common_dir, self.root / ".git")
            self.assertTrue(repo.at_head(head))
            self.assertFalse(repo.at_head(base))
            self.assertTrue(repo.delivered_at("source", delivery, head))
            self.assertFalse(repo.delivered_at("source", level, head))
            self.assertEqual(repo.read("map.umap", level), b"actual map bytes")
            saved = repo.write("map.umap", b"revised map", level)
            self.assertEqual(self.store.read("map.umap", saved), b"revised map")
        self.assertTrue(self.store.at_head(base))
        self.assertEqual((self.root / "source").read_bytes(), b"old")
        self.assertTrue(GitRepository(self.linked(relative=True)).at_head(base))

    def test_exact_published_entry_at_actual_head(self):
        name = "Room.umap"
        base = self.commit({name: b"map"})
        self.git("commit", "--allow-empty", "-qm", "freeze")
        head = self.git("rev-parse", "HEAD")
        same = self.store.same_entry_at_head
        self.assertTrue(same(name, base, head))
        self.assertFalse(same(name, base, base))
        dangling = self.git("commit-tree", head + "^{tree}", "-m", "unpublished")
        for version in (dangling, "0" * 40, "HEAD"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                same(name, version, head)
        with self.assertRaises(ValueError):
            same("Other.umap", base, head)
        self.git("update-index", "--chmod=+x", "--", name)
        self.git("commit", "-qm", "different mode, same blob")
        self.assertFalse(same(name, base, self.git("rev-parse", "HEAD")))
        self.git("update-index", "--chmod=-x", "--", name)
        changed = self.commit({name: b"MAP"})
        self.assertFalse(same(name, base, changed))

    def test_gitfile_must_be_registered_to_this_exact_tree(self):
        head = self.commit({"item": b"versioned"})
        a, b = self.linked(), self.linked()
        repo = GitRepository(a)
        marker = a / ".git"
        admin = Path(self.git("-C", str(a), "rev-parse", "--absolute-git-dir"))
        for file, value in (
            (marker, (b / ".git").read_bytes()),
            (marker, f"gitdir: {self.root.as_posix()}/.git\n".encode()),
            (marker, f"gitdir: {admin.as_posix()}/../{admin.name}\n".encode()),
            (marker, marker.read_bytes() + b"second line\n"),
            (admin / "gitdir", (b / ".git").as_posix().encode()),
            (admin / "commondir", (self.root / ".git").as_posix().encode()),
            (admin / "commondir", b"../../..\n"),
        ):
            original = file.read_bytes()
            with self.subTest(file=file, value=value):
                try:
                    self.replace_metadata(file, value)
                    self.assertRaises(ValueError, GitRepository, a)
                    self.assertRaises(ValueError, repo.read, "item", head)
                finally:
                    self.replace_metadata(file, original)
        self.assertEqual(repo.read("item", head), b"versioned")
        duplicate = a.parent / "metadata"
        duplicate.hardlink_to(marker)
        self.assertRaises(ValueError, GitRepository, a)
        duplicate.unlink()
        actual = (a, admin, self.root / ".git")
        for i in range(3):
            rows = [str(v if i != j else b) for j, v in enumerate(actual)]
            with patch.object(GitRepository, "_git", return_value=("\n".join(rows) + "\nsha1\n").encode()):
                self.assertRaises(ValueError, GitRepository, a)

    def test_redirected_worktree_or_admin_directory_rejected(self):
        self.commit({"item": b"data"})
        linked = self.linked()
        alias = linked.parent / "alias"
        def redirect(folder, target):
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(target), str(folder))
            else:
                folder.symlink_to(target, target_is_directory=True)
        redirect(alias, linked)
        self.assertRaises(ValueError, GitRepository, alias)
        admin = Path(self.git("-C", str(linked), "rev-parse", "--absolute-git-dir"))
        other = admin.with_name("redirect")
        redirect(other, admin)
        self.replace_metadata(linked / ".git", f"gitdir: {other.as_posix()}\n".encode())
        self.assertRaises(ValueError, GitRepository, linked)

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

    def test_noop_reuses_only_the_path_publication(self):
        head = self.commit({"one": b"same", "two": b"same"})
        first = self.store.write("one", b"same", head)
        second = self.store.write("two", b"same", head)
        ref = "refs/heads/studio-deliveries"
        tree = self.git("rev-parse", second + "^{tree}")
        empty = self.git("commit-tree", tree, "-p", second, "-m", "old empty publication")
        for check, args in ((self.store.write, ("one", b"same", empty)),
                            (self.store.delivered_at, ("one", empty, head))):
            with self.assertRaisesRegex(ValueError, "Unpublished"):
                check(*args)
        self.git("update-ref", ref, empty, second)
        self.assertTrue(self.store.delivered_at("one", first, head))
        for wrong in (head, second, empty):
            self.assertFalse(self.store.delivered_at("one", wrong, head))
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.store.write("one", b"same", None)
        with patch.object(self.store, "_git", wraps=self.store._git) as git:
            for base in (first, second, empty):
                self.assertEqual(self.store.write("one", b"same", base), first)
            self.assertEqual(self.store.write("two", b"same", empty), second)
            self.assertFalse({"commit-tree", "update-ref"} & {c.args[0] for c in git.call_args_list})
        self.assertEqual(self.git("rev-parse", ref), empty)
        changed = self.store.write("one", b"different", first)
        self.assertFalse(self.store.delivered_at("one", changed, head))
        reverted = self.store.write("one", b"same", changed)
        with self.assertRaisesRegex(ValueError, "version conflict"):
            self.store.write("one", b"same", first)
        self.assertEqual(self.store.write("one", b"same", reverted), reverted)

    def test_noop_rechecks_a_concurrent_delivery(self):
        first = self.store.write("item", b"first", None)
        original = self.store._check_base
        other = GitRepository(self.root)
        def race(*args):
            result = original(*args)
            if args[1] == first:
                other.write("item", b"second", first)
            return result
        with patch.object(self.store, "_check_base", race), self.assertRaisesRegex(ValueError, "version conflict"):
            self.store.write("item", b"first", first)
        self.assertEqual(self.store.read("item", self.git("rev-parse", "studio-deliveries")), b"second")

    def test_mode_change_is_not_a_noop(self):
        first = self.commit({"script": b"same"})
        self.git("update-ref", "refs/heads/studio-deliveries", first)
        self.git("update-index", "--chmod=+x", "script")
        self.git("commit", "-qm", "executable")
        head = self.git("rev-parse", "HEAD")
        self.assertFalse(self.store.delivered_at("script", first, head))
        changed = self.store.write("script", b"same", head)
        self.assertNotEqual(changed, first)
        self.assertTrue(self.store.delivered_at("script", changed, head))
        self.assertEqual(self.store.write("script", b"same", changed), changed)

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
        with patch.object(self.store, "_store_lfs", side_effect=AssertionError("rewrote LFS object")):
            self.assertEqual(self.store.write(name, b"scene", saved), saved)
        media.write_bytes(b"wrong")
        self.assertRaises(ValueError, self.store.read, name, saved)
        self.assertRaises(ValueError, self.store.write, name, b"scene", saved)
        self.assertEqual(media.read_bytes(), b"wrong")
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
