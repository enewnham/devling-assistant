import asyncio
from pathlib import Path

import httpx2 as httpx

from ..work.tickets import Ticket

QUERY = "query Ticket($id: String!) { issue(id: $id) { identifier title url parent { identifier } } }"


def read_key(path: Path) -> str:
    if path.stat().st_mode & 0o077:
        raise PermissionError
    for line in path.read_text().splitlines():
        name, _, value = line.partition("=")
        if name == "LINEAR_API_KEY" and (key := value.strip().strip("\"'")):
            return key
    raise ValueError


class Linear:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def observe(self, key: str) -> Ticket:
        token = await asyncio.to_thread(read_key, self.path)
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.post(
                    "https://api.linear.app/graphql",
                    headers={"Authorization": token},
                    json={"query": QUERY, "variables": {"id": key}},
                )
                response.raise_for_status()
                data = response.json()
            if not isinstance(data, dict) or data.get("errors"):
                raise ValueError
            issue = data["data"]["issue"]
            parent = issue["parent"]
            ticket = Ticket(
                key=issue["identifier"],
                title=issue["title"],
                url=issue["url"],
                parent=parent["identifier"] if parent is not None else None,
            )
            if ticket.key != key or not ticket.title.strip():
                raise ValueError
            return ticket
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise ValueError("Linear lookup failed") from error
