"""Small atomic-write primitives shared by data pipelines."""

import json
import os


def _replace_from_tmp(path, writer):
    path = os.fspath(path)
    tmp = path + ".tmp"
    try:
        writer(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def atomic_write_json(path, data, **dump_kwargs):
    def _write(tmp):
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, **dump_kwargs)

    _replace_from_tmp(path, _write)


def atomic_write_parquet(path, frame, **parquet_kwargs):
    _replace_from_tmp(path, lambda tmp: frame.to_parquet(tmp, **parquet_kwargs))
