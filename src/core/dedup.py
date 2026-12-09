"""Duplicate and visually similar emoji detection via SHA-256 + dHash Union-Find."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .emoji_scanner import EmojiItem, compute_file_sha256


@dataclass(slots=True)
class DuplicateGroup:
    """A cluster of exact or visually similar emojis with a recommended keep item."""

    group_id: int
    kind: Literal["exact", "similar"]
    items: list[EmojiItem]
    max_distance: int

    @property
    def keep_item(self) -> EmojiItem:
        """Return the highest-priority item recommended to keep."""
        return self.items[0]

    def recommended_delete_ids(self) -> list[str]:
        """Return IDs of redundant copies (leaving keep_item untouched)."""
        return [item.id for item in self.items[1:]]


def hamming_distance(h1: int, h2: int) -> int:
    """Compute bit Hamming distance between two 64-bit integer hashes."""
    return (h1 ^ h2).bit_count()


def _keep_priority(item: EmojiItem) -> tuple[int, int, int, float]:
    """Sort key descending for choosing the best copy to keep in a duplicate group."""
    area = item.width * item.height
    return (
        1 if item.is_animated else 0,
        area,
        item.size_bytes,
        -item.mtime,
    )


class _UnionFind:
    """Compact disjoint-set structure."""

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def find_duplicate_groups(
    items: list[EmojiItem], max_hamming: int = 6
) -> list[DuplicateGroup]:
    """Cluster exact byte duplicates and visually similar emojis into DuplicateGroup objects."""
    n = len(items)
    if n < 2:
        return []

    uf = _UnionFind(n)
    exact_pairs: set[tuple[int, int]] = set()

    # 1. Exact content duplicates (size-bucketed: only hash items sharing identical byte size)
    by_size: dict[int, list[int]] = {}
    for idx, item in enumerate(items):
        if item.size_bytes > 0:
            by_size.setdefault(item.size_bytes, []).append(idx)

    by_sha: dict[str, list[int]] = {}
    for idxs in by_size.values():
        if len(idxs) < 2:
            continue
        for idx in idxs:
            item = items[idx]
            if not item.content_sha256 and item.ori_path.is_file():
                item.content_sha256 = compute_file_sha256(item.ori_path)
            if item.content_sha256:
                by_sha.setdefault(item.content_sha256, []).append(idx)

    for indices in by_sha.values():
        if len(indices) > 1:
            first = indices[0]
            for other in indices[1:]:
                uf.union(first, other)
                exact_pairs.add((min(first, other), max(first, other)))

    # 2. Perceptual dHash similarity (O(N^2) with XOR bit_count is ~1ms for 700 items in Python)
    if max_hamming >= 0:
        hashes = [item.dhash for item in items]
        valid = [item.width > 0 and item.height > 0 for item in items]
        for i in range(n):
            if not valid[i]:
                continue
            hi = hashes[i]
            for j in range(i + 1, n):
                if not valid[j]:
                    continue
                if (hi ^ hashes[j]).bit_count() <= max_hamming:
                    uf.union(i, j)

    clusters: dict[int, list[int]] = {}
    for idx in range(n):
        root = uf.find(idx)
        clusters.setdefault(root, []).append(idx)

    groups: list[DuplicateGroup] = []
    gid = 1
    for idxs in clusters.values():
        if len(idxs) < 2:
            continue

        # Determine if every item in cluster shares the exact same sha256
        shas = {items[i].content_sha256 for i in idxs if items[i].content_sha256}
        is_exact = len(shas) == 1 and len(idxs) == sum(
            1 for i in idxs if items[i].content_sha256 == next(iter(shas))
        )
        max_dist = 0
        if not is_exact:
            for a_pos in range(len(idxs)):
                ha = items[idxs[a_pos]].dhash
                for b_pos in range(a_pos + 1, len(idxs)):
                    d = (ha ^ items[idxs[b_pos]].dhash).bit_count()
                    if d > max_dist:
                        max_dist = d

        cluster_items = [items[i] for i in idxs]
        cluster_items.sort(key=_keep_priority, reverse=True)
        groups.append(
            DuplicateGroup(
                group_id=gid,
                kind="exact" if is_exact else "similar",
                items=cluster_items,
                max_distance=max_dist,
            )
        )
        gid += 1

    # Show exact duplicates first, then larger groups
    groups.sort(key=lambda g: (0 if g.kind == "exact" else 1, -len(g.items), g.max_distance))
    for i, grp in enumerate(groups, start=1):
        grp.group_id = i
    return groups
