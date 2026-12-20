"""Box arithmetic on (x1, y1, x2, y2) tuples."""


def area(b):
    return max(b[2] - b[0], 0.0) * max(b[3] - b[1], 0.0)


def intersection(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(w, 0.0) * max(h, 0.0)


def iou(a, b):
    i = intersection(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def nested(a, b):
    m = min(area(a), area(b))
    return intersection(a, b) / m if m > 0 else 0.0
