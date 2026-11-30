import runpy
from pathlib import Path


def test_loopback_demo_returns_only_verified_counts(capsys):
    script = Path(__file__).resolve().parents[1] / "scripts" / "demo.py"
    demo = runpy.run_path(str(script))

    assert demo["run_demo"]() == {
        "tickets_created": 7,
        "viewer_reads_allowed": 1,
        "role_denials": 3,
        "cross_tenant_not_found": 3,
        "concurrent_updates_applied": 1,
        "stale_updates_rejected": 7,
        "tickets_deleted": 1,
        "tenant_a_ticket_pages": 2,
        "tenant_a_tickets_remaining": 4,
        "tenant_a_audit_events": 7,
        "tenant_b_audit_events": 2,
        "revoked_key_rejections": 1,
        "replacement_key_reads_allowed": 1,
        "expired_key_rejections": 1,
    }
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == ""
