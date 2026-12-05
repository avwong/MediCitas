"""Escritura por fragmentos con el esquema explícito del contrato crudo."""

import pyarrow as pa
import pyarrow.parquet as pq

from .schema import SCHEMAS


def write_entity(directory, entity, groups, observe):
    folder = directory / entity
    folder.mkdir()
    count, files = 0, []
    for rows in groups:
        table = pa.Table.from_pylist(rows, schema=SCHEMAS[entity])
        file = folder / f"part-{len(files):05d}.parquet"
        pq.write_table(table, file, compression="snappy", version="1.0", coerce_timestamps="us")
        count += table.num_rows
        files.append(file.relative_to(directory).as_posix())
        observe("part_written")
    if not files:
        file = folder / "part-00000.parquet"
        pq.write_table(pa.Table.from_pylist([], schema=SCHEMAS[entity]), file,
                       compression="snappy", version="1.0", coerce_timestamps="us")
        files.append(file.relative_to(directory).as_posix())
        observe("part_written")
    return {"row_count": count, "files": files}
