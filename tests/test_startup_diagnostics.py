"""Startup diagnostics expose only a stable stage (and allowlisted SQLSTATE)."""
import io
import os
from contextlib import redirect_stderr
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
import psycopg
import server


class Diagnostics(unittest.TestCase):
    canary = "PRIVATE_FIXTURE_DO_NOT_LOG"
    config = b'{"role":"planning","databaseBackend":"postgres","repositories":["fixture"],"publicKeys":[]}'

    def assert_cli(self, stage, *, config=None, dsn=None, invalid_read=None):
        env = {"STUDIO_CLOUD_HOST":"test.onrender.com","PORT":"14444",
               "STUDIO_MCP_TOKEN":self.canary*2}
        if dsn is not None:
            env["STUDIO_POSTGRES_DSN"] = dsn
        out = io.StringIO()
        with patch.dict(os.environ,env,clear=True), \
             patch.object(sys,"argv",["server.py","--render","--config","/"+self.canary]), \
             patch.object(Path,"read_bytes",return_value=config or self.config,side_effect=invalid_read), \
             redirect_stderr(out), self.assertRaises(SystemExit) as code:
            server.main()
        self.assertEqual(code.exception.code,2)
        self.assertEqual(out.getvalue().splitlines()[-1],"server.py: error: startup failed: "+stage)
        self.assertNotIn(self.canary,out.getvalue())

    def test_inputs(self):
        self.assert_cli("stage=config_missing",invalid_read=FileNotFoundError(self.canary))
        self.assert_cli("stage=config_read",invalid_read=PermissionError(self.canary))
        self.assert_cli("stage=config_parse",config=self.canary.encode())
        self.assert_cli("stage=config_parse",config=b'{"role":"planning","private":"'+self.canary.encode()+b'"}')
        self.assert_cli("stage=dsn_missing")
        self.assert_cli("stage=dsn_parse",dsn=self.canary)
        self.assert_cli("stage=dsn_policy expected sslmode=verify-full",dsn="sslmode=require password="+self.canary)
        with patch.object(server,"bootstrap",side_effect=ImportError(self.canary)):
            self.assert_cli("stage=dependency_import")

    def test_driver_failures(self):
        dsn="sslmode=verify-full password="+self.canary
        with patch("psycopg.connect",side_effect=psycopg.errors.InvalidPassword(self.canary)):
            self.assert_cli("stage=db_connect sqlstate=28P01",dsn=dsn)
            self.assert_cli("stage=ca_file_unreadable",dsn=dsn+" sslrootcert=/missing/"+self.canary)
        class CustomState(psycopg.Error):
            sqlstate="LEAK1"
        with patch("psycopg.connect",side_effect=CustomState(self.canary)):
            self.assert_cli("stage=db_connect sqlstate=unreported",dsn=dsn+" sslrootcert=system")
        denied=psycopg.errors.InsufficientPrivilege(self.canary)
        cm=MagicMock()
        with patch("psycopg.connect",return_value=cm), \
             patch("planning.store.Store._initialize",side_effect=denied):
            self.assert_cli("stage=db_schema sqlstate=42501",dsn=dsn)
        cm.__enter__.return_value.execute.side_effect=denied
        with patch("psycopg.connect",return_value=cm):
            self.assert_cli("stage=db_transaction sqlstate=42501",dsn=dsn)


    def test_unreported_connection_hints_never_publish_message(self):
        # Even a driver message containing a DSN, fake path or arbitrary server
        # error cannot add anything except one of the fixed hints to CLI output.
        dsn="sslmode=verify-full password="+self.canary
        for marker,hint in [
            ("could not translate host name","dns"),("Connection refused","refused"),
            ("Network is unreachable","unreachable"),("timeout expired","timeout"),
            ("does not match host name","tls_hostname"),("certificate verify failed","tls_trust"),
            ("could not open certificate file","tls_client_file"),("channel binding is required","channel_binding"),
            ("FATAL: password authentication failed","auth"),("endpoint ID is not specified","endpoint"),
            ("received invalid response to SSL negotiation","tls_negotiation"),("unrecognized words","unknown"),
        ]:
            with self.subTest(hint=hint), patch("psycopg.connect",
                    side_effect=psycopg.OperationalError(marker+" "+dsn+" /private/"+self.canary)):
                self.assert_cli("stage=db_connect sqlstate=unreported hint="+hint,dsn=dsn)
