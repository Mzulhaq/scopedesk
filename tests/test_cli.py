import json

import pytest

from scopedesk.cli import main


def test_cli_issue_and_revoke(tmp_path, capsys):
    args = ["--database-url", f"sqlite:///{tmp_path / 'cli.db'}"]
    assert main([*args, "tenant-create", "demo"]) == 0
    tenant = json.loads(capsys.readouterr().out)
    assert main([*args, "key-issue", tenant["id"], "--role", "viewer"]) == 0
    key = json.loads(capsys.readouterr().out)
    assert key["token"].startswith("sd_")
    assert main([*args, "key-revoke", key["id"]]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == {"revoked": True}
    assert key["token"] not in output.out + output.err


def test_cli_config_error_redacted(capsys):
    assert main(["--database-url", "bad://USER:PASSWORD@host", "tenant-create", "demo"]) == 1
    output = capsys.readouterr()
    assert "PASSWORD" not in output.out + output.err
    assert json.loads(output.err) == {"error": "invalid_database_url"}


@pytest.mark.parametrize("style", ["separate", "equals"])
def test_misplaced_database_url_never_echoes_credentials(capsys, style):
    url = "postgresql+psycopg://demo:SYNTHETIC_PASSWORD@localhost/demo"
    extra = ["--database-url", url] if style == "separate" else [f"--database-url={url}"]
    with pytest.raises(SystemExit) as exc:
        main(["tenant-create", "demo", *extra])
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert "SYNTHETIC_PASSWORD" not in output.out + output.err
    assert json.loads(output.err) == {"error": "invalid_command_arguments"}


def test_subparser_diagnostic_is_redacted(capsys):
    with pytest.raises(SystemExit):
        main(["key-issue", "tenant", "--role", "SYNTHETIC_SECRET"])
    assert "SYNTHETIC_SECRET" not in capsys.readouterr().err


@pytest.mark.parametrize("port", ["-1", "65536"])
def test_invalid_port_rejected_before_database_creation(tmp_path, capsys, port):
    path = tmp_path / "never-created.db"
    with pytest.raises(SystemExit) as exc:
        main(["--database-url", f"sqlite:///{path}", "serve", "--port", port])
    assert exc.value.code == 2
    assert not path.exists()
    assert json.loads(capsys.readouterr().err) == {"error": "invalid_command_arguments"}
