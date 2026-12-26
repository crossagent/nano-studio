"""Read-only source migration, bounded client changes, byte-identical history and fail-closed staging."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ops"))
import working_agent_release as release


class ReleaseTest(unittest.TestCase):
    def test_client_rebinding_preserves_other_sections_and_comments(self):
        old,new = Path("D:/old"),Path("D:/new")
        lines=["# preserved\n[profile.example]\nvalue = 5\n"]
        for k,r in [("studio","planning"),("studio_service","service")]:
            lines.append("[mcp_servers."+k+"]\n")
            for n,v in release.client_entry(old,r).items(): lines.append(f"{n} = {json.dumps(v)}  # kept\n")
        original="".join(lines).replace("\n","\r\n").encode()
        changed=release.migrate_client(original,old,new)
        self.assertEqual(changed.count(b"# kept"),4)
        self.assertTrue(changed.startswith(lines[0].replace("\n","\r\n").encode()))
        self.assertNotIn(b"studio_service",changed)
        with self.assertRaises(ValueError): release.migrate_client(changed,old,new)

    def test_migrate_only_single_local_identity(self):
        old=dict(role="service",provider="a",root="D:/root",repositories={"p":"D:/p"},abilities={"writing":1},readOnly=False)
        self.assertEqual(release.migrate_local(old),dict(role="working_agent",agent="a",**{k:v for k,v in old.items() if k not in ("role","provider")}))
        for extras in [{"unknown":1},{"harness":{"port":23456}}]:
            with self.assertRaises(ValueError): release.migrate_local({**old,**extras})

    def test_copy_including_committed_wal_no_clobber_no_source_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b = Path(tmp)/"old.db",Path(tmp)/"new.db"
            db = sqlite3.connect(a)
            try:
                db.execute("PRAGMA journal_mode=wal")
                for ddl in ["pipelines(id,spec)","projects(id,body)","plans(project,version,spec)","tasks(project,id,body)"]:
                    db.execute("CREATE TABLE "+ddl)
                db.execute("INSERT INTO tasks VALUES ('p','a','historical review: 先前签名')")
                db.commit()
                before = release.rows(db)
                self.assertEqual(release.clone_timeline(a,b),before)
                with self.assertRaises(ValueError): release.clone_timeline(a,b)
                self.assertEqual(release.rows(db),before)
            finally: db.close()
