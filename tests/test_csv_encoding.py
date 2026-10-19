# -*- coding: utf-8 -*-
"""中文 CSV 上传的验收（P0-6）。

前端曾把文件读成二进制字符串再 `btoa(unescape(encodeURIComponent(...)))`，
非 ASCII 字节会被二次编码，中文表头到服务端就成了乱码。这里锁住后端口径：
带 BOM 的 UTF-8 中文表头，上传后预览里的列名必须与原文件一字不差。
"""

from __future__ import annotations

import base64

from pmx.api.app import API_VERSION

BASE = f"/api/{API_VERSION}"
CSV_TEXT = "\ufeff受试者编号,时间,浓度,剂量\nS1,0,0.00,100\nS1,1,8.20,100\nS1,4,5.10,100\n"


def _project(client, code: str) -> str:
    return client.post(f"{BASE}/prj/projects", headers={"X-User-Id": "admin"},
                       json={"code": code, "name": f"{code} 项目", "indication": "x",
                             "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
                             "compliance_owner_id": "u-q"}).json()["data"]["project_id"]


def test_中文表头带BOM上传后列名不变(client):
    pid = _project(client, "P-CSV-UTF8")
    payload = base64.b64encode(CSV_TEXT.encode("utf-8")).decode("ascii")
    imported = client.post(f"{BASE}/ext/imports/upload", headers={"X-User-Id": "admin"},
                           json={"project_id": pid, "filename": "中文数据.csv",
                                 "content_base64": payload, "kind": "csv"})
    assert imported.status_code == 201, imported.text
    object_key = imported.json()["data"]["object_key"]

    registered = client.post(f"{BASE}/dat/datasets", headers={"X-User-Id": "admin"},
                             json={"dataset_code": "DS-CN", "project_id": pid,
                                   "layer": "L0", "domain": "RAW",
                                   "source_object_key": object_key})
    assert registered.status_code == 201, registered.text

    preview = client.post(f"{BASE}/dat/datasets/DS-CN/preview",
                          headers={"X-User-Id": "admin"},
                          json={"project_id": pid, "version": 1, "allow_unlocked": True})
    assert preview.status_code == 200, preview.text
    rows = preview.json()["data"]["rows"]
    assert rows, "预览应当有行"
    assert list(rows[0].keys()) == ["受试者编号", "时间", "浓度", "剂量"]
    assert rows[0]["受试者编号"] == "S1"
    assert float(rows[2]["浓度"]) == 5.1
