import os


def available_backup_dir(path, logger=None):
    """Return a usable backup directory, or None when its drive is offline."""
    if not path:
        return None
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    if drive and not os.path.exists(drive + os.sep):
        if logger is not None:
            logger.warning("备份盘离线，跳过 manifest 外置备份: %s", path)
        return None
    return path
