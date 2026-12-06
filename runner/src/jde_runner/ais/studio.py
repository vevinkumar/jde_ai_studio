"""Orchestrator Studio services over AIS: the calls the Studio's Import page and its test run make.

  StudioClient.login() / logout()                    /jderest/studio/login, /jderest/studio/logout
  upload(file_name, data) -> (upload id, file list)  importexport/uploadFile: the server unpacks the zip and gives
                                                     each object a status
  save(upload id, selection)                         importexport/saveUploadedFile: imports the selected objects
  names()                                            udo/getList/<ORCH|SREQ|RULE>: UDO name -> OMW name
  get(kind, omw)                                     udo/getSingle: the stored object
  run(name, inputs)                                  client/orchestrator/<name>: Run Orchestration
"""
from __future__ import annotations

import base64
import json
import secrets
import string
import urllib.parse

from .client import AisError, _Base

STUDIO = "/jderest/studio"
STUDIO_DEVICE = "JDE__Studio"
READY, EXISTS, SHARED, LOCKED = "ready_to_submit", "file_exists", "only_shared_records", "no_update_allowed"
UDO_KINDS = ("ORCH", "SREQ", "RULE")
PLAN_KEYS = ("directory", "fileName", "duplicate", "udoFileName", "type", "shortDesc", "subType", "productCode",
             "category", "wfAction", "wfNextVersion", "wfOverwriteVersion", "wfName", "wfState")


class StudioClient(_Base):
    def _headers(self) -> dict:
        h = super()._headers()
        h["jde-AIS-Auth-Device"] = STUDIO_DEVICE
        if self.token:
            h["jde-AIS-Auth"] = self.token
            h["jde-User-Name"] = self.username
        return h

    def login(self) -> dict:
        if not self.password:
            raise AisError("no saved AIS password: run python -m jde_runner ais-login in a terminal")
        body = {"environment": self.environment, "role": self.settings.role, "username": self.settings.user,
                "password": self.password}
        return self._signed_on(self.call(STUDIO + "/login", body))

    def logout(self) -> None:
        if self.token:
            try:
                self.call(STUDIO + "/logout", {"token": self.token})
            except AisError:
                pass
            self.token = None

    def upload(self, file_name: str, data: bytes):
        uid = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(9))
        name = urllib.parse.quote(file_name)
        res = self.call(f"{STUDIO}/importexport/uploadFile/{name}/{uid}/application-x-zip-compressed/true/1",
                        {"metaData": base64.b64encode(data).decode("ascii")})
        files = res.get("fileList") if isinstance(res, dict) else None
        if not files:
            raise AisError("upload: the Studio found no importable files in the zip")
        return uid, files

    def save(self, uid: str, selection: list) -> dict:
        res = self.call(f"{STUDIO}/importexport/saveUploadedFile/{uid}",
                        {"metaData": json.dumps(selection), "user": self.address_number})
        return res if isinstance(res, dict) else {}

    def names(self) -> dict:
        """{(type, UDO name): OMW name}; the user's personal record wins over a shared one."""
        out = {}
        for kind in UDO_KINDS:
            res = self.call(f"{STUDIO}/udo/getList/{kind}", {})
            for x in res if isinstance(res, list) else []:
                if not isinstance(x, dict):
                    continue
                key = (kind, str(x.get("name") or ""))
                if x.get("omwObjectName") and (x.get("group") == "Personal" or key not in out):
                    out[key] = x["omwObjectName"]
        return out

    def get(self, kind: str, omw: str):
        res = self.call(f"{STUDIO}/udo/getSingle/{kind}/{urllib.parse.quote(omw)}", {})
        meta = res.get("metaData") if isinstance(res, dict) else None
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                pass
        return res, meta

    def run(self, name: str, inputs: dict):
        """Run the signed-in user's orchestration as the Studio's Run Orchestration does
        -> (status, response, error)."""
        try:
            res = self.call(f"{STUDIO}/client/orchestrator/{urllib.parse.quote(name)}", dict(inputs))
        except AisError as e:
            return "ERROR", {}, str(e)
        if not isinstance(res, dict):
            return "ERROR", {"response": res}, "the response is not an object"
        return str(res.get("jde__status") or "SUCCESS"), res, ""


def plan(files: list, overwrite: bool):
    """The Studio's upload list -> (selection to import, [(file entry, reason skipped)])."""
    take, skip = [], []
    for f in files:
        if not isinstance(f, dict):
            continue
        msg = f.get("message", "")
        if f.get("noUpdateAllowed") or msg == LOCKED:
            skip.append((f, "no update allowed at its current status (reserve it in the Studio first)"))
        elif msg == SHARED:
            skip.append((f, "exists only as a shared object: reserve it in the Studio, then import again"))
        elif f.get("uploadFile") or msg == READY:
            take.append(f)
        elif f.get("duplicate") or msg == EXISTS:
            if overwrite:
                take.append(f)
            else:
                skip.append((f, "already exists as your object (import with overwrite to replace it)"))
        else:
            skip.append((f, f"not importable: {msg}"))
    sel = [{k: f.get(k) for k in PLAN_KEYS} | {"message": READY, "disable": bool(f.get("noUpdateAllowed")),
                                                "uploadFile": True} for f in take]
    return sel, skip
