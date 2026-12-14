import io
import json
import logging
import tempfile
from typing import Any

import ckan.plugins.toolkit as tk
import sedonadb
from ckan.lib.files import get_storage
from ckan.lib.io import get_ckan_temp_directory

log = logging.getLogger(__name__)


def gztr_json_file_as_dict(file_path: str) -> dict:
    """Get the data from a JSON file from the gztr storage as a Python dictionary"""
    gztr_storage = get_storage("gztr")
    file_info = gztr_storage.analyze(file_path)
    file_bytes = gztr_storage.content(file_info)
    file_str = file_bytes.decode("utf-8").strip()
    file_dict = json.loads(file_str)
    return file_dict


def gztr_get_collection(collection_id: str) -> dict:
    collections = gztr_json_file_as_dict("collections.json")
    collection = next((c for c in collections if c["id"] == collection_id), None)
    if not collection:
        return tk.abort(404, f"Collection with id {collection_id} not found.")
    return collection


def gztr_stac_item_show(collection_id: str, item_id: str) -> dict[str, Any]:
    try:
        ckan_site_url = tk.config["ckan.site_url"]
        # Read the collection GeoJSON file data from the gztr storage
        # TODO: Get GeoParquet file from STAC definition
        gztr_storage = get_storage("gztr")
        # Load {collection_id}.parquet file into Apache SedonaDB dataframe and label the view as collection
        location = f"{collection_id}.parquet"
        parquet_file_info = gztr_storage.analyze(location)
        parquet_file_bytes = gztr_storage.content(parquet_file_info)
        with tempfile.TemporaryDirectory() as tmpdir:
            with tempfile.NamedTemporaryFile(
                dir=tmpdir, suffix=".parquet"
            ) as parquet_tempfile:
                parquet_tempfile.write(parquet_file_bytes)
                parquet_tempfile.seek(0)
                sd = sedonadb.connect()
                df = sd.read_parquet(parquet_tempfile.name)
                df.to_view("item")
                buffer = io.BytesIO()
                if "bbox" not in df.columns:
                    df = sd.sql(f"""
                    SELECT *, [ST_XMIN(geometry), ST_YMIN(geometry), ST_XMAX(geometry), ST_YMAX(geometry)] as bbox FROM item WHERE item.id = '{item_id}'
                    """)
                if df.count() > 1:
                    log.error(
                        f"Found more than one feature with the same ID {item_id} when IDs should be unique in Collection with ID {collection_id}."
                    )
                    return tk.abort(500, "Internal server error")
                df.to_pyogrio(
                    buffer,
                    driver="GeoJSON",
                    layer_options={"ID_FIELD": "id", "ID_TYPE": "String"},
                )
                output = io.TextIOWrapper(buffer, encoding="utf-8").read()
                item = json.loads(output)["features"][0]
                item["stac_version"] = "1.1.0"
                item["collection"] = collection_id
                item["properties"]["id"] = item["id"]
                item["bbox"] = item["properties"]["bbox"]
                item["links"] = [
                    {
                        "href": f"{ckan_site_url}/gztr/stac/collections/{collection_id}/items/{item_id}",
                        "rel": "self",
                        "type": "application/json",
                    },
                    {
                        "href": f"{ckan_site_url}/gztr/stac/collections/{collection_id}",
                        "rel": "collection",
                        "type": "application/json",
                    },
                ]
    except Exception:
        log.exception(
            f"Error while attempting to retrieve STAC item from collection ID {collection_id} and item ID {item_id}."
        )
        return tk.abort(500, "Internal server error")

    return item
