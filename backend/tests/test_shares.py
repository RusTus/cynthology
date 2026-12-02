

def test_smb_fast_sync_switch():
    from cynthology.shares import smb_block
    s = {"name": "BACKUPS", "path": "/volume1/BACKUPS", "read_users": ["rustus"], "write_users": ["rustus"], "smb": True}
    assert "strict sync" not in smb_block(s)                          # (default: flushes wait for the drives)
    assert "   strict sync = no" in smb_block({**s, "_fast_sync": True})
