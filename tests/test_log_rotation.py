"""Tests for size-based rotation of the collector's plain-text log file.

The collector appends one line every polling interval and never truncated
the file, so collector.log grew without bound (130+ MB in production).
These tests pin the rotation: the active file stays under the size limit,
a fixed number of backups is kept, and the oldest backup is dropped.
"""

import collector_docker


def _write_lines(path, count, width=100, max_bytes=1000, backups=3):
    line = "x" * (width - 1)  # + "\n" == width bytes
    for _ in range(count):
        collector_docker.log_to_file(line, path=str(path), max_bytes=max_bytes, backup_count=backups)


def test_log_is_written_without_rotation_below_the_limit(tmp_path):
    log = tmp_path / "collector.log"

    _write_lines(log, 5)

    assert log.read_text().count("\n") == 5
    assert not (tmp_path / "collector.log.1").exists()


def test_log_rotates_when_it_would_exceed_the_limit(tmp_path):
    log = tmp_path / "collector.log"

    _write_lines(log, 15)  # 1500 bytes against a 1000-byte limit

    assert log.stat().st_size <= 1000
    assert (tmp_path / "collector.log.1").exists()
    total = sum(p.read_text().count("\n") for p in tmp_path.iterdir())
    assert total == 15  # nothing lost while within the backup count


def test_only_backup_count_backups_are_kept(tmp_path):
    log = tmp_path / "collector.log"

    _write_lines(log, 100, backups=3)

    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["collector.log", "collector.log.1", "collector.log.2", "collector.log.3"]


def test_an_oversized_existing_log_is_rotated_on_the_first_write(tmp_path):
    log = tmp_path / "collector.log"
    log.write_text("old\n" * 1000)  # 4000 bytes, already over the limit

    _write_lines(log, 1)

    assert (tmp_path / "collector.log.1").read_text() == "old\n" * 1000
    assert log.read_text().count("\n") == 1


def test_rotation_is_disabled_when_max_bytes_is_zero(tmp_path):
    log = tmp_path / "collector.log"

    _write_lines(log, 50, max_bytes=0)

    assert log.read_text().count("\n") == 50
    assert not (tmp_path / "collector.log.1").exists()


def test_log_write_errors_never_raise(tmp_path):
    missing_dir = tmp_path / "does-not-exist" / "collector.log"

    collector_docker.log_to_file("line", path=str(missing_dir), max_bytes=1000, backup_count=3)
