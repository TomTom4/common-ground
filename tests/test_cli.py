from common_ground.cli import main
from common_ground.config import CONFIG_FILE


def test_init_prompts_and_writes_config(tmp_path, monkeypatch, capsys):
    answers = iter(["gcp", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    code = main(["init", str(tmp_path)])

    assert code == 0
    assert 'provider = "gcp"' in (tmp_path / CONFIG_FILE).read_text()
    captured = capsys.readouterr()
    assert captured.out.splitlines()[1:] == [
        "provider: gcp",
        "region: europe-west1",
        f"next_step: run `common-ground open {tmp_path}`",
    ]
    assert "Which cloud provider?" in captured.err  # prompts never pollute stdout


def test_typed_error_goes_to_stderr_with_exit_code(tmp_path, capsys):
    (tmp_path / CONFIG_FILE).write_text('provider = "azure"\n')

    code = main(["init", str(tmp_path)])

    assert code == 1
    err = capsys.readouterr().err
    assert "error: UNKNOWN_PROVIDER" in err


def test_bare_path_means_open():
    from common_ground.cli import normalize_argv

    assert normalize_argv(["."]) == ["open", "."]
    assert normalize_argv([]) == ["open", "."]
    assert normalize_argv(["init", "x"]) == ["init", "x"]
    assert normalize_argv(["--help"]) == ["--help"]
