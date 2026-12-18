"""角色附属浮窗的位置仲裁；只移动浮窗，不限制用户拖动角色。"""
from PyQt6.QtCore import QPoint, QRect


def bubble_position(body, area, size, obstacles=()):
    safe = area.adjusted(4, 4, -4, -4)
    width, height = min(size.width(), safe.width()), min(size.height(), safe.height())
    blocked = [QRect(rect) for rect in obstacles if not rect.isEmpty()]
    body = QRect(body)
    cluster = QRect(body)
    for rect in blocked:
        cluster = cluster.united(rect)
    # 聊天气泡仍从人物头部左上方伸出；状态栏只作为碰撞障碍，不作为默认锚点。
    left = body.center().x() - width + 6
    right = body.center().x() + 15
    above, below = body.top() - height - 6, body.bottom() + 7
    horizontal = (left, right) if left >= safe.left() else (right, left)
    vertical = (above, below) if above >= safe.top() else (below, above)
    candidates = [QPoint(x, y) for y in vertical for x in horizontal]
    cx = body.center().x() - width // 2
    candidates += [QPoint(cx, cluster.top() - height - 6),
                  QPoint(cx, cluster.bottom() + 7),
                  QPoint(cluster.left() - width - 6, body.top() - height // 2),
                  QPoint(cluster.right() + 7, body.top() - height // 2),
                  QPoint(cx, body.top() - height - 6), QPoint(cx, body.bottom() + 7)]
    best, score = None, None
    for index, point in enumerate(candidates):
        point.setX(max(safe.left(), min(point.x(), safe.right() - width + 1)))
        point.setY(max(safe.top(), min(point.y(), safe.bottom() - height + 1)))
        rect = QRect(point.x(), point.y(), width, height)
        overlaps = [rect.intersected(other) for other in blocked]
        collision = sum(max(0, item.width()) * max(0, item.height()) for item in overlaps)
        pet_overlap = rect.intersected(body)
        penalty = (collision, max(0, pet_overlap.width()) * max(0, pet_overlap.height()), index)
        if score is None or penalty < score:
            best, score = point, penalty
    return best
