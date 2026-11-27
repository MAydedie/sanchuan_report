"""Fill gaps between selected entities using unambiguous, in-scope historical relationships."""

import re
from collections import defaultdict


def _reachable(adjacency, left, right, skip=None):
    stack = [left]
    seen = {left}
    while stack:
        node = stack.pop()
        if node == right:
            return True
        for other in adjacency[node] - seen:
            if frozenset((node, other)) != skip:
                seen.add(other)
                stack.append(other)
    return False


def reviewed_connectors(text, table_ids, chosen_pairs, edges):
    """Only propose a missing bridge when there is no competing route between its endpoints."""
    if re.search(
        r"分别统计后|分别计算后|分开查询|各自统计|分成两张|不关联|不要关联|无需关联|不做关联|各自独立", text
    ):
        return []
    adjacency = defaultdict(set)
    for left, right in chosen_pairs:
        adjacency[left].add(right)
        adjacency[right].add(left)

    candidates = defaultdict(list)
    for edge in edges.values():
        left, right = edge["left"], edge["right"]
        if left not in table_ids or right not in table_ids or _reachable(adjacency, left, right):
            continue
        if not edge["historical"] or not edge.get("match_quotes") or not edge.get("operands"):
            continue
        candidates[frozenset((left, right))].append(edge)

    # Include ambiguous pairs in the route search; their existence can also make a
    # different link non-unique. Never choose a path by dictionary or model order.
    for pair in candidates:
        left, right = pair
        adjacency[left].add(right)
        adjacency[right].add(left)
    result = []
    for pair, group in candidates.items():
        if len(group) != 1:
            continue
        edge = group[0]
        if not _reachable(adjacency, edge["left"], edge["right"], skip=pair):
            result.append(edge)
    return result
