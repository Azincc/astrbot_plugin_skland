"""
Skland API - Ported from Rust implementation
Handles device ID generation, authentication, and sign-in flow
"""

import asyncio
import base64
import gzip
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from astrbot.api import logger
from Crypto.Cipher import AES, DES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Util.Padding import pad

# Constants from Rust source
USER_AGENT = "Mozilla/5.0 (Linux; Android 12; SM-A5560 Build/V417IR; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/101.0.4951.61 Safari/537.36; SKLand/1.52.1"
LOGIN_USER_AGENT = "Skland/1.0.1 (com.hypergryph.skland; build:100001014; Android 31; ) Okhttp/4.11.0"

DES_RULE = {
    "appId": {"cipher": "DES", "is_encrypt": 1, "key": "uy7mzc4h", "obfuscated_name": "xx"},
    "box": {"is_encrypt": 0, "obfuscated_name": "jf"},
    "canvas": {"cipher": "DES", "is_encrypt": 1, "key": "snrn887t", "obfuscated_name": "yk"},
    "clientSize": {"cipher": "DES", "is_encrypt": 1, "key": "cpmjjgsu", "obfuscated_name": "zx"},
    "organization": {"cipher": "DES", "is_encrypt": 1, "key": "78moqjfc", "obfuscated_name": "dp"},
    "os": {"cipher": "DES", "is_encrypt": 1, "key": "je6vk6t4", "obfuscated_name": "pj"},
    "platform": {"cipher": "DES", "is_encrypt": 1, "key": "pakxhcd2", "obfuscated_name": "gm"},
    "plugins": {"cipher": "DES", "is_encrypt": 1, "key": "v51m3pzl", "obfuscated_name": "kq"},
    "pmf": {"cipher": "DES", "is_encrypt": 1, "key": "2mdeslu3", "obfuscated_name": "vw"},
    "protocol": {"is_encrypt": 0, "obfuscated_name": "protocol"},
    "referer": {"cipher": "DES", "is_encrypt": 1, "key": "y7bmrjlc", "obfuscated_name": "ab"},
    "res": {"cipher": "DES", "is_encrypt": 1, "key": "whxqm2a7", "obfuscated_name": "hf"},
    "rtype": {"cipher": "DES", "is_encrypt": 1, "key": "x8o2h2bl", "obfuscated_name": "lo"},
    "sdkver": {"cipher": "DES", "is_encrypt": 1, "key": "9q3dcxp2", "obfuscated_name": "sc"},
    "status": {"cipher": "DES", "is_encrypt": 1, "key": "2jbrxxw4", "obfuscated_name": "an"},
    "subVersion": {"cipher": "DES", "is_encrypt": 1, "key": "eo3i2puh", "obfuscated_name": "ns"},
    "svm": {"cipher": "DES", "is_encrypt": 1, "key": "fzj3kaeh", "obfuscated_name": "qr"},
    "time": {"cipher": "DES", "is_encrypt": 1, "key": "q2t3odsk", "obfuscated_name": "nb"},
    "timezone": {"cipher": "DES", "is_encrypt": 1, "key": "1uv05lj5", "obfuscated_name": "as"},
    "tn": {"cipher": "DES", "is_encrypt": 1, "key": "x9nzj1bp", "obfuscated_name": "py"},
    "trees": {"cipher": "DES", "is_encrypt": 1, "key": "acfs0xo4", "obfuscated_name": "pi"},
    "ua": {"cipher": "DES", "is_encrypt": 1, "key": "k92crp1t", "obfuscated_name": "bj"},
    "url": {"cipher": "DES", "is_encrypt": 1, "key": "y95hjkoo", "obfuscated_name": "cf"},
    "version": {"is_encrypt": 0, "obfuscated_name": "version"},
    "vpw": {"cipher": "DES", "is_encrypt": 1, "key": "r9924ab5", "obfuscated_name": "ca"},
}

DES_TARGET = {
    "protocol": 102,
    "organization": "UWXspnCCJN4sfYlNfqps",
    "appId": "default",
    "os": "web",
    "version": "3.0.0",
    "sdkver": "3.0.0",
    "box": "",
    "rtype": "all",
    "subVersion": "1.0.0",
    "time": 0,
}

BROWSER_ENV = {
    "plugins": "MicrosoftEdgePDFPluginPortableDocumentFormatinternal-pdf-viewer1,MicrosoftEdgePDFViewermhjfbmdgcfjbbpaeojofohoefgiehjai1",
    "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 Edg/129.0.0.0",
    "canvas": "259ffe69",
    "timezone": -480,
    "platform": "Win32",
    "url": "https://www.skland.com/",
    "referer": "",
    "res": "1920_1080_24_1.25",
    "clientSize": "0_0_1080_1920_1920_1080_1920_1080",
    "status": "0011",
}

RSA_PUBLIC_KEY = "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCmxMNr7n8ZeT0tE1R9j/mPixoinPkeM+k4VGIn/s0k7N5rJAfnZ0eMER+QhwFvshzo0LNmeUkpR8uIlU/GEVr8mN28sKmwd2gpygqj0ePnBmOW4v0ZVwbSYK+izkhVFk2V/doLoMbWy6b+UnA8mkjvg0iYWRByfRsK2gdl7llqCwIDAQAB"


@dataclass
class SignInResult:
    """Result of a sign-in attempt"""

    success: bool
    game: str
    nickname: str
    channel: str
    awards: list[str] = field(default_factory=list)
    error: str = ""
    # 游戏内可见的 UID：明日方舟用绑定 uid，终末地用当前角色的 roleId。
    uid: str = ""
    server_name: str = ""

    @property
    def signed_today(self) -> bool:
        if self.success:
            return True
        error = (self.error or "").lower()
        return any(k in error for k in ("已签到", "请勿重复", "重复签到", "already", "签到过", "今日已"))


@dataclass
class UserBinding:
    """User binding info"""

    app_code: str
    game_name: str
    nickname: str
    channel_name: str
    uid: str
    game_id: int
    roles: list[dict] = field(default_factory=list)


@dataclass
class Credential:
    """Skland credential"""

    token: str
    cred: str


@dataclass
class QRLoginSession:
    """QR login session data"""

    scan_id: str
    scan_url: str
    apps: list[dict] = field(default_factory=list)


class SklandAPI:
    """Skland API client"""

    def __init__(self, max_retries: int = 3):
        self.max_retries = max_retries
        self._client: httpx.AsyncClient | None = None
        self._did: str | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=30.0)
        return self._client

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _request(
        self,
        method: str,
        url: str,
        headers: dict | None = None,
        json_data: dict | None = None,
    ) -> dict:
        """Make HTTP request with retry logic"""
        client = await self._get_client()
        last_error = None

        for attempt in range(1, self.max_retries + 1):
            try:
                if method.upper() == "GET":
                    resp = await client.get(url, headers=headers)
                else:
                    resp = await client.post(url, headers=headers, json=json_data)
                return resp.json()
            except Exception as e:
                last_error = e
                if attempt < self.max_retries:
                    await self._sleep(1)

        raise last_error or Exception(f"Request failed after {self.max_retries} attempts")

    async def _sleep(self, seconds: float):
        await asyncio.sleep(seconds)

    # ==================== QR Login ====================

    def _get_qr_login_headers(self) -> dict:
        """Get browser-like headers for Hypergryph QR login."""
        return {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36 Edg/144.0.0.0",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Origin": "https://user.hypergryph.com",
            "Referer": "https://user.hypergryph.com/",
        }

    async def create_qr_login(self) -> QRLoginSession:
        """Create a Hypergryph QR login session."""
        response = await self._request(
            "POST",
            "https://as.hypergryph.com/general/v1/gen_scan/login",
            headers=self._get_qr_login_headers(),
            json_data={},
        )

        if response.get("status") != 0:
            msg = response.get("msg") or response.get("message") or "Unknown error"
            raise Exception(f"生成登录二维码失败: {msg}")

        data = response.get("data") or {}
        scan_id = data.get("scanId")
        scan_url = data.get("scanUrl")
        if not scan_id or not scan_url:
            raise Exception("生成登录二维码失败: 响应缺少 scanId 或 scanUrl")

        return QRLoginSession(
            scan_id=scan_id,
            scan_url=scan_url,
            apps=data.get("enableScanAppList", []),
        )

    async def _get_token_by_scan_code(self, scan_code: str) -> str:
        """Exchange scanCode for a Hypergryph account token."""
        response = await self._request(
            "POST",
            "https://as.hypergryph.com/user/auth/v1/token_by_scan_code",
            headers=self._get_qr_login_headers(),
            json_data={"scanCode": scan_code},
        )

        if response.get("status") != 0:
            msg = response.get("msg") or response.get("message") or "Unknown error"
            raise Exception(f"扫码登录失败: {msg}")

        token = (response.get("data") or {}).get("token")
        if not isinstance(token, str) or not token:
            raise Exception("扫码登录失败: 响应缺少 token")
        return token

    async def poll_qr_login_token(
        self,
        scan_id: str,
        timeout: float = 120,
        interval: float = 2.0,
        cancel_event: asyncio.Event | None = None,
    ) -> str | None:
        """Poll QR login status until confirmed and return account token, or None if cancelled."""
        if cancel_event is not None and cancel_event.is_set():
            return None
        if timeout <= 0:
            raise TimeoutError("二维码登录超时，请重新发送 /skdlogin")

        # Apply one deadline to all status requests, retries, sleeps and the token exchange.
        poll = asyncio.create_task(self._poll_qr_login(scan_id, interval, cancel_event))
        tasks: list[asyncio.Task] = [poll]
        if cancel_event is not None:
            tasks.append(asyncio.create_task(cancel_event.wait()))
        try:
            done, _ = await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if cancel_event is not None and cancel_event.is_set():
                return None
            if poll not in done:
                raise TimeoutError("二维码登录超时，请重新发送 /skdlogin")
            return poll.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _poll_qr_login(
        self, scan_id: str, interval: float, cancel_event: asyncio.Event | None
    ) -> str | None:
        headers = self._get_qr_login_headers()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return None

            response = await self._request(
                "GET",
                f"https://as.hypergryph.com/general/v1/scan_status?scanId={scan_id}",
                headers=headers,
            )

            if cancel_event is not None and cancel_event.is_set():
                return None

            status = response.get("status")
            data = response.get("data") or {}

            if status == 0:
                scan_code = data.get("scanCode")
                if not isinstance(scan_code, str) or not scan_code:
                    raise Exception("扫码登录失败: 响应缺少 scanCode")
                return await self._get_token_by_scan_code(scan_code)

            if status in (100, 101):
                await self._sleep(interval)
                continue

            if status in (3, 4):
                raise Exception(response.get("msg") or response.get("message") or "二维码已失效或登录已取消")

            logger.warning(
                f"Unexpected QR login status: status={status}, msg={response.get('msg')}"
            )
            raise Exception(f"扫码登录状态异常: {status}")

    # ==================== Device ID Generation ====================

    def _des_encrypt(self, key: bytes, data: bytes) -> bytes:
        """DES encryption with null padding (ECB mode)"""
        # Pad data to multiple of 8 bytes with null bytes
        padding_len = 8 - (len(data) % 8)
        padded_data = data + (b"\x00" * padding_len)

        # Use 8-byte key for single DES
        key_8 = key[:8].ljust(8, b"\x00")

        cipher = DES.new(key_8, DES.MODE_ECB)
        result = b""
        for i in range(0, len(padded_data), 8):
            block = padded_data[i : i + 8]
            result += cipher.encrypt(block)
        return result

    def _apply_des_rules(self, data: dict) -> dict:
        """Apply DES encryption rules to data"""
        result = {}
        for key, value in data.items():
            str_value = str(value) if not isinstance(value, str) else value
            rule = DES_RULE.get(key)

            if rule:
                if rule.get("is_encrypt") == 1:
                    des_key = rule["key"].encode("utf-8")
                    encrypted = self._des_encrypt(des_key, str_value.encode("utf-8"))
                    result[rule["obfuscated_name"]] = base64.b64encode(encrypted).decode()
                else:
                    result[rule["obfuscated_name"]] = value
            else:
                result[key] = value

        return result

    def _get_tn(self, data: dict) -> str:
        """Generate tn hash input"""
        sorted_keys = sorted(data.keys())
        result = ""
        for key in sorted_keys:
            value = data[key]
            if isinstance(value, int):
                result += str(value * 10000)
            elif isinstance(value, dict):
                result += self._get_tn(value)
            else:
                result += str(value) if value else ""
        return result

    def _aes_encrypt(self, data: bytes, key: bytes) -> str:
        """AES-128-CBC encryption"""
        encoded_b64 = base64.b64encode(data)
        # Pad to multiple of 16
        pad_len = 16 - (len(encoded_b64) % 16)
        if pad_len < 16:
            encoded_b64 += b"\x00" * pad_len

        iv = b"0102030405060708"
        cipher = AES.new(key, AES.MODE_CBC, iv)
        padded = pad(encoded_b64, 16)
        encrypted = cipher.encrypt(padded)
        return encrypted.hex()

    def _get_smid(self) -> str:
        """Generate smid"""
        time_str = datetime.now().strftime("%Y%m%d%H%M%S")
        uid = str(uuid.uuid4())
        v = f"{time_str}{hashlib.md5(uid.encode()).hexdigest()}00"
        smsk_web = hashlib.md5(f"smsk_web_{v}".encode()).digest()
        suffix = smsk_web[:7].hex()
        return f"{v}{suffix}0"

    async def get_device_id(self) -> str:
        """Generate device ID (dId)"""
        if self._did:
            return self._did

        # Generate UUID and priId
        uid = str(uuid.uuid4())
        pri_id_hash = hashlib.md5(uid.encode()).digest()[:8]
        pri_id_hex = pri_id_hash.hex()

        # RSA encrypt UUID
        public_key_der = base64.b64decode(RSA_PUBLIC_KEY)
        rsa_key = RSA.import_key(public_key_der)
        cipher_rsa = PKCS1_v1_5.new(rsa_key)
        encrypted_uid = cipher_rsa.encrypt(uid.encode())
        ep_base64 = base64.b64encode(encrypted_uid).decode()

        # Build browser fingerprint
        in_ms = int(time.time() * 1000)
        browser = dict(BROWSER_ENV)
        browser["vpw"] = str(uuid.uuid4())
        browser["trees"] = str(uuid.uuid4())
        browser["svm"] = in_ms
        browser["pmf"] = in_ms

        # Build target data
        des_target = dict(DES_TARGET)
        des_target["smid"] = self._get_smid()
        des_target.update(browser)

        # Generate tn
        tn_input = self._get_tn(des_target)
        des_target["tn"] = hashlib.md5(tn_input.encode()).hexdigest()

        # Apply DES rules and compress
        des_result = self._apply_des_rules(des_target)
        json_str = json.dumps(des_result, separators=(",", ":"))
        compressed = gzip.compress(json_str.encode(), compresslevel=2)

        # AES encrypt
        encrypted = self._aes_encrypt(compressed, pri_id_hex.encode())

        # Request device ID
        response = await self._request(
            "POST",
            "https://fp-it.portal101.cn/deviceprofile/v4",
            json_data={
                "appId": "default",
                "compress": 2,
                "data": encrypted,
                "encode": 5,
                "ep": ep_base64,
                "organization": "UWXspnCCJN4sfYlNfqps",
                "os": "web",
            },
        )

        if response.get("code") != 1100:
            raise Exception(f"Device ID generation failed: {response}")

        self._did = f"B{response['detail']['deviceId']}"
        return self._did

    # ==================== Authentication ====================

    def _generate_signature(
        self, token: str, path: str, body_or_query: str, did: str
    ) -> tuple[str, dict]:
        """Generate request signature"""
        timestamp = int(time.time()) - 2
        header_ca = {
            "platform": "3",
            "timestamp": str(timestamp),
            "dId": did,
            "vName": "1.0.0",
        }
        header_ca_str = json.dumps(header_ca, separators=(",", ":"))

        s = f"{path}{body_or_query}{timestamp}{header_ca_str}"
        hmac_result = hmac.new(token.encode(), s.encode(), hashlib.sha256).hexdigest()
        sign = hashlib.md5(hmac_result.encode()).hexdigest()

        return sign, header_ca

    def _get_base_headers(self, did: str) -> dict:
        """Get base headers for API requests"""
        return {
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "gzip",
            "Connection": "close",
            "X-Requested-With": "com.hypergryph.skland",
            "dId": did,
        }

    def _get_login_headers(self, did: str) -> dict:
        """Get headers for Hypergryph authentication requests"""
        return {
            "User-Agent": LOGIN_USER_AGENT,
            "Accept-Encoding": "gzip",
            "Connection": "close",
            "dId": did,
        }

    async def get_authorization(self, user_token: str) -> str:
        """Get authorization code from user token"""
        did = await self.get_device_id()
        headers = self._get_login_headers(did)

        response = await self._request(
            "POST",
            "https://as.hypergryph.com/user/oauth2/v2/grant",
            headers=headers,
            json_data={"appCode": "4ca99fa6b56cc2ba", "token": user_token, "type": 0},
        )

        if response.get("status") != 0:
            msg = response.get("message") or response.get("msg") or "Unknown error"
            raise Exception(f"Authorization failed: {msg}")

        data = response.get("data") or {}
        code = data.get("code")
        if not isinstance(code, str) or not code:
            raise Exception("Authorization failed: 响应缺少 code")
        return code

    async def get_credential(self, authorization: str) -> Credential:
        """Get credential from authorization code"""
        did = await self.get_device_id()
        headers = self._get_login_headers(did)

        response = await self._request(
            "POST",
            "https://zonai.skland.com/web/v1/user/auth/generate_cred_by_code",
            headers=headers,
            json_data={"code": authorization, "kind": 1},
        )

        if response.get("code") != 0:
            raise Exception(f"Credential failed: {response.get('message', 'Unknown error')}")

        data = response["data"]
        return Credential(token=data["token"], cred=data["cred"])

    def _get_signed_headers(
        self,
        url: str,
        method: str,
        body: str | None,
        cred: Credential,
        did: str,
    ) -> dict:
        """Get headers with signature"""
        parsed = urlparse(url)
        path = parsed.path
        query = parsed.query or ""

        if method.upper() == "GET":
            sign, header_ca = self._generate_signature(cred.token, path, query, did)
        else:
            sign, header_ca = self._generate_signature(cred.token, path, body or "", did)

        headers = self._get_base_headers(did)
        headers["cred"] = cred.cred
        headers["sign"] = sign
        headers.update({k: str(v) for k, v in header_ca.items()})

        return headers

    # ==================== Binding & Sign-In ====================

    async def get_binding_list(self, cred: Credential) -> list[UserBinding]:
        """Get user's game bindings"""
        did = await self.get_device_id()
        url = "https://zonai.skland.com/api/v1/game/player/binding"
        headers = self._get_signed_headers(url, "GET", None, cred, did)

        response = await self._request("GET", url, headers=headers)

        if response.get("code") != 0:
            msg = response.get("message", "Unknown error")
            if msg == "用户未登录":
                raise Exception("用户登录已过期，请重新登录")
            raise Exception(f"获取绑定列表失败: {msg}")

        bindings = []
        for item in response.get("data", {}).get("list", []):
            app_code = item.get("appCode", "")
            if app_code not in ("arknights", "endfield"):
                continue

            for binding in item.get("bindingList", []):
                bindings.append(
                    UserBinding(
                        app_code=app_code,
                        game_name=binding.get("gameName", "Unknown"),
                        nickname=binding.get("nickName", "Unknown"),
                        channel_name=binding.get("channelName", "Unknown"),
                        uid=binding.get("uid", ""),
                        game_id=binding.get("gameId", 1),
                        roles=binding.get("roles", []),
                    )
                )

        return bindings

    async def sign_arknights(self, cred: Credential, binding: UserBinding) -> SignInResult:
        """Sign in for Arknights"""
        did = await self.get_device_id()
        url = "https://zonai.skland.com/api/v1/game/attendance"
        body = json.dumps({"gameId": binding.game_id, "uid": binding.uid}, separators=(",", ":"))
        headers = self._get_signed_headers(url, "POST", body, cred, did)

        response = await self._request(
            "POST",
            url,
            headers=headers,
            json_data={"gameId": binding.game_id, "uid": binding.uid},
        )

        # Log the response for debugging
        logger.info(f"[明日方舟] {binding.nickname} sign-in response: {json.dumps(response, ensure_ascii=False)}")

        result = SignInResult(
            success=response.get("code") == 0,
            game="明日方舟",
            nickname=binding.nickname,
            channel=binding.channel_name,
            uid=str(binding.uid) if binding.uid is not None else "",
        )
        if not result.success:
            result.error = response.get("message") or "未知原因"
            return result

        for award in response.get("data", {}).get("awards", []):
            name = award.get("resource", {}).get("name", "Unknown")
            count = award.get("count", 1)
            result.awards.append(f"{name} × {count}")
        return result

    async def sign_endfield(self, cred: Credential, binding: UserBinding) -> list[SignInResult]:
        """Sign in for Endfield (multiple roles)"""
        results = []
        roles = binding.roles

        if not roles:
            return [
                SignInResult(
                    success=False,
                    game="终末地",
                    nickname=binding.nickname,
                    channel=binding.channel_name,
                    error="没有角色数据",
                )
            ]

        did = await self.get_device_id()
        url = "https://zonai.skland.com/web/v1/game/endfield/attendance"

        for role in roles:
            role_nickname = role.get("nickname") or binding.nickname
            role_id = role.get("roleId", "")
            server_id = role.get("serverId", "")
            server_name = role.get("serverName") or ""

            headers = self._get_signed_headers(url, "POST", "", cred, did)
            headers["Content-Type"] = "application/json"
            headers["sk-game-role"] = f"3_{role_id}_{server_id}"
            headers["referer"] = "https://game.skland.com/"
            headers["origin"] = "https://game.skland.com/"

            client = await self._get_client()
            resp = await client.post(url, headers=headers)
            response = resp.json()

            # Log the response for debugging
            logger.info(f"[终末地] {role_nickname} sign-in response: {json.dumps(response, ensure_ascii=False)}")

            result = SignInResult(
                success=response.get("code") == 0,
                game="终末地",
                nickname=role_nickname,
                channel=binding.channel_name,
                uid=str(role_id) if role_id is not None else "",
                server_name=server_name,
            )
            results.append(result)
            if not result.success:
                result.error = response.get("message") or "未知原因"
                continue

            award_ids = response.get("data", {}).get("awardIds", [])
            resource_map = response.get("data", {}).get("resourceInfoMap", {})

            for award in award_ids:
                aid = award.get("id", "")
                if aid in resource_map:
                    info = resource_map[aid]
                    name = info.get("name", "Unknown")
                    count = info.get("count", 1)
                    result.awards.append(f"{name} × {count}")

        return results

    async def do_full_sign_in(self, user_token: str) -> tuple[list[SignInResult], str]:
        """
        Complete sign-in flow for a user token

        Returns: (list of results, nickname)
        """
        # Get authorization
        auth_code = await self.get_authorization(user_token)

        # Get credential
        cred = await self.get_credential(auth_code)

        # Get bindings
        bindings = await self.get_binding_list(cred)

        if not bindings:
            return [], ""

        nickname = bindings[0].nickname if bindings else ""
        results = []

        for binding in bindings:
            if binding.app_code == "arknights":
                result = await self.sign_arknights(cred, binding)
                results.append(result)
            elif binding.app_code == "endfield":
                endfield_results = await self.sign_endfield(cred, binding)
                results.extend(endfield_results)

        return results, nickname

    async def check_sign_in_status(self, user_token: str) -> tuple[dict[str, bool], str]:
        """
        Check sign-in status without signing in

        Returns: ({game: signed_today}, nickname)
        """
        try:
            results, nickname = await self.do_full_sign_in(user_token)

            status = {"arknights": False, "endfield": False}

            for r in results:
                if r.game == "明日方舟":
                    # If already signed, message will say so
                    status["arknights"] = r.signed_today
                elif r.game == "终末地":
                    status["endfield"] = r.signed_today

            return status, nickname
        except Exception:
            return {"arknights": False, "endfield": False}, ""
