from agent.settings import load_settings


def test_values_come_from_the_env_file(tmp_path):
    (tmp_path / ".env").write_text("AWS_REGION=ap-south-1\nJOBS_TABLE=jobs-agent\n")
    env = load_settings(tmp_path, {})
    assert env == {"AWS_REGION": "ap-south-1", "JOBS_TABLE": "jobs-agent"}








