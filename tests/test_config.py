from pathlib import Path

import pytest

from common_ground.config import (
    CONFIG_FILE,
    Config,
    ConfigError,
    Provider,
    init,
    load,
)


def write(repo: Path, text: str) -> None:
    (repo / CONFIG_FILE).write_text(text)


class TestLoad:
    def test_reads_provider_and_region(self, tmp_path):
        write(tmp_path, 'provider = "gcp"\nregion = "europe-west1"\n')
        assert load(tmp_path) == Config(provider=Provider.GCP, region="europe-west1")

    def test_region_defaults_per_provider(self, tmp_path):
        write(tmp_path, 'provider = "aws"\n')
        assert load(tmp_path).region == "eu-west-1"

    def test_missing_file(self, tmp_path):
        with pytest.raises(ConfigError) as e:
            load(tmp_path)
        assert e.value.code == "CONFIG_NOT_FOUND"

    def test_missing_provider(self, tmp_path):
        write(tmp_path, 'region = "europe-west1"\n')
        with pytest.raises(ConfigError) as e:
            load(tmp_path)
        assert e.value.code == "PROVIDER_NOT_SET"

    def test_unknown_provider(self, tmp_path):
        write(tmp_path, 'provider = "azure"\n')
        with pytest.raises(ConfigError) as e:
            load(tmp_path)
        assert e.value.code == "UNKNOWN_PROVIDER"
        assert "gcp" in str(e.value) and "aws" in str(e.value)

    def test_invalid_toml(self, tmp_path):
        write(tmp_path, "provider = \n")
        with pytest.raises(ConfigError) as e:
            load(tmp_path)
        assert e.value.code == "INVALID_CONFIG"


class FakeAsk:
    def __init__(self, *answers: str):
        self.answers = list(answers)
        self.questions: list[tuple[str, list[str], str | None]] = []

    def __call__(self, question: str, choices: list[str], default: str | None = None) -> str:
        self.questions.append((question, choices, default))
        return self.answers.pop(0)


class TestInit:
    def test_asks_provider_then_region_and_writes_file(self, tmp_path):
        ask = FakeAsk("aws", "us-east-1")
        config = init(tmp_path, ask)

        assert config == Config(provider=Provider.AWS, region="us-east-1")
        assert [q[1] for q in ask.questions] == [["gcp", "aws"], []]
        assert ask.questions[1][2] == "eu-west-1"  # region default follows the provider
        assert load(tmp_path) == config

    def test_empty_region_answer_uses_default(self, tmp_path):
        config = init(tmp_path, FakeAsk("gcp", ""))
        assert config.region == "europe-west1"

    def test_existing_config_is_kept_without_asking(self, tmp_path):
        write(tmp_path, 'provider = "gcp"\nregion = "us-central1"\n')
        ask = FakeAsk()
        assert init(tmp_path, ask) == Config(provider=Provider.GCP, region="us-central1")
        assert ask.questions == []

    def test_existing_file_without_provider_keeps_other_keys(self, tmp_path):
        write(tmp_path, 'region = "us-central1"\n')
        ask = FakeAsk("gcp")
        config = init(tmp_path, ask)
        assert config == Config(provider=Provider.GCP, region="us-central1")
        assert len(ask.questions) == 1  # region already set: not asked again

    def test_unknown_provider_answer_is_asked_again(self, tmp_path):
        ask = FakeAsk("azure", "gcp", "")
        assert init(tmp_path, ask).provider is Provider.GCP
        assert len(ask.questions) == 3


class TestPaths:
    def test_defaults(self, tmp_path):
        write(tmp_path, 'provider = "gcp"\n')
        paths = load(tmp_path).paths
        assert (paths.infra, paths.services) == ("infra", "services")

    def test_custom_paths(self, tmp_path):
        write(tmp_path, 'provider = "gcp"\n\n[paths]\ninfra = "deploy/terraform"\nservices = "apps"\n')
        paths = load(tmp_path).paths
        assert (paths.infra, paths.services) == ("deploy/terraform", "apps")

    def test_partial_paths_keep_other_default(self, tmp_path):
        write(tmp_path, 'provider = "gcp"\n\n[paths]\nservices = "apps"\n')
        assert load(tmp_path).paths.infra == "infra"

    @pytest.mark.parametrize("bad", ["../elsewhere", "/etc", "infra/../../x"])
    def test_paths_must_stay_inside_repo(self, tmp_path, bad):
        write(tmp_path, f'provider = "gcp"\n\n[paths]\ninfra = "{bad}"\n')
        with pytest.raises(ConfigError) as e:
            load(tmp_path)
        assert e.value.code == "PATH_OUTSIDE_REPO"

    def test_init_keeps_paths_table(self, tmp_path):
        write(tmp_path, '[paths]\ninfra = "tf"\n')
        config = init(tmp_path, FakeAsk("aws", ""))
        assert config.provider is Provider.AWS
        assert config.paths.infra == "tf"
        assert load(tmp_path).paths.infra == "tf"

    def test_unknown_paths_key_is_a_typed_error(self, tmp_path):
        write(tmp_path, 'provider = "gcp"\n\n[paths]\ninfr = "tf"\n')
        with pytest.raises(ConfigError) as e:
            load(tmp_path)
        assert e.value.code == "INVALID_CONFIG"
        assert "infr" in str(e.value) and "infra" in str(e.value)
