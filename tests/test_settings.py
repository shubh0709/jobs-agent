from agent.settings import load_settings


def test_values_come_from_the_env_file(tmp_path):
    (tmp_path / ".env").write_text("AWS_REGION=ap-south-1\nJOBS_TABLE=jobs-agent\n")
    env = load_settings(tmp_path, {})
    assert env == {"AWS_REGION": "ap-south-1", "JOBS_TABLE": "jobs-agent"}


def test_values_already_in_the_environment_win(tmp_path):
    (tmp_path / ".env").write_text("AWS_REGION=ap-south-1\n")
    assert load_settings(tmp_path, {"AWS_REGION": "us-east-1"})["AWS_REGION"] == (
        "us-east-1"
    )


def test_the_token_file_fills_the_token_setting(tmp_path):
    (tmp_path / "token.json").write_text('{"refresh_token": "r"}')
    env = load_settings(tmp_path, {})
    assert env["GOOGLE_TOKEN_JSON"] == '{"refresh_token": "r"}'


def test_a_token_already_in_the_environment_is_not_replaced(tmp_path):
    (tmp_path / "token.json").write_text("from-file")
    env = load_settings(tmp_path, {"GOOGLE_TOKEN_JSON": "from-env"})
    assert env["GOOGLE_TOKEN_JSON"] == "from-env"


def test_no_files_means_nothing_is_added(tmp_path):
    assert load_settings(tmp_path, {}) == {}
