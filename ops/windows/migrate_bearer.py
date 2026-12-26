"""Rewrap a legacy CurrentUser DPAPI MCP bearer for a newly provisioned private role directory."""
import argparse
from pathlib import Path
import win32crypt


def migrate(source, destination):
    if source.name != "service.dpapi" or destination.name != "working_agent.dpapi":
        raise ValueError("expected old/new role labels")
    if source.is_symlink() or destination.exists():
        raise ValueError("refuse linked source or existing destination")
    label, value = win32crypt.CryptUnprotectData(source.read_bytes(),None,None,None,1)
    if label != "service": raise ValueError("unexpected credential purpose")
    wrapped = win32crypt.CryptProtectData(value,"working_agent",None,None,None,1)
    if win32crypt.CryptUnprotectData(wrapped,None,None,None,1) != ("working_agent",value):
        raise ValueError("new role credential failed round trip")
    with destination.open("xb") as f: f.write(wrapped)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source",type=Path); p.add_argument("destination",type=Path)
    a = p.parse_args(); migrate(a.source,a.destination)
