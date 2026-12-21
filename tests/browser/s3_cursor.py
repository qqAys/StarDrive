"""Launch a temporary, loopback-only S3 service and exercise two real SDK pages."""

import os
from pathlib import Path
import subprocess
import sys


def verify(endpoint):
    from app.storage.drivers.s3.backend import S3Storage, S3Config
    from app.ui.components.directory_cursor import open_directory
    from app.ui.components.folder_tree import list_folders

    config = S3Config(endpoint, "us-east-1", "cursor-sample", "synthetic", "synthetic")
    backend = S3Storage(config, "reader")
    client = backend.client
    try:
        client.create_bucket(Bucket=config.bucket)
        expected = {f"项目-{i:04}.txt" for i in range(1001)}
        for name in sorted(expected | {".hidden", "folder/inner.txt"}):
            client.put_object(
                Bucket=config.bucket, Key=f"{backend.root_prefix}/{name}", Body=b"x"
            )
        client.put_object(
            Bucket=config.bucket, Key="users/other/private.txt", Body=b"x"
        )
        expected.update({"folder", ".hidden"})
        requests = []

        def record(params, **kwargs):
            requests.append("ContinuationToken" in params)

        client.meta.events.register("before-parameter-build.s3.ListObjectsV2", record)
        cursor = open_directory(backend, Path("."))
        try:
            filters = ("", "all", (None, None), (None, None))
            paths = []
            for i in range(1, 12):
                rows, state = cursor.page(dict(page=i, rowsPerPage=100), filters, None)
                paths.extend(row["path"] for row in rows)
                if i == 1:
                    assert requests == [False]
            assert len(paths) == state["rowsNumber"] == len(expected)
            assert set(paths) == expected
            rows, _ = cursor.page({}, filters, None)
            assert [r["path"] for r in rows] == paths[:15]
            rows, _ = cursor.page({"sortBy": "name"}, ("1000", *filters[1:]), None)
            assert [r["path"] for r in rows] == ["项目-1000.txt"]
            assert requests == [False, True]
            print(
                f"{len(paths)} unique entries, {len(requests)} ListObjectsV2 requests"
            )
        finally:
            cursor.close()
        assert list_folders(backend, Path(".")) == [Path("folder")]
        assert not list_folders(backend, Path("folder"))
        print("S3 folder tree: root and child verified")
    finally:
        backend.close()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        from moto.server import ThreadedMotoServer

        server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
        server.start()
        try:
            _, port = server.get_host_and_port()
            subprocess.run(
                ["uv", "run", "--locked", "python", __file__, str(port)],
                env={**os.environ, "PYTHONPATH": "."},
                check=True,
            )
        finally:
            server.stop()
    else:
        verify(f"http://127.0.0.1:{int(sys.argv[1])}")
