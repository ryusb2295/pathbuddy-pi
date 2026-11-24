"""길안내 판단: 경로(웨이포인트)와 현재 위치, 방위각을 비교해서 디바이스에 보낼 명령을 정한다.

좌표는 미터 단위 평면 좌표 (x=동쪽, y=북쪽). GPS 경로는 to_local() 로 변환해서 넣는다.
"""
import math


def bearing(a, b):
    """a -> b 방향의 방위각(북=0, 시계방향)."""
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


def ang_diff(a, b):
    return (a - b + 180) % 360 - 180


def to_local(lat, lon, lat0, lon0):
    """위경도 -> 기준점(lat0, lon0) 기준 미터 좌표. 수 km 범위에서는 평면 근사로 충분."""
    return ((lon - lon0) * 111_320 * math.cos(math.radians(lat0)), (lat - lat0) * 110_540)


def cross_track(p, a, b):
    """점 p 와 선분 a-b 사이 최단거리."""
    ax, ay = b[0] - a[0], b[1] - a[1]
    seg2 = ax * ax + ay * ay
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / seg2))
    return math.dist(p, (a[0] + t * ax, a[1] + t * ay))


class Navigator:
    def __init__(self, waypoints, reach=3.0, off_route=8.0, back_on_route=5.0, turn_ahead=5.0, dwell=0.6):
        if len(waypoints) < 2:
            raise ValueError("웨이포인트는 2개 이상이어야 합니다")
        self.wp = [tuple(map(float, w)) for w in waypoints]
        self.reach = reach                  # 웨이포인트 도달 반경(m)
        self.off_route = off_route          # 경로에서 이만큼 벗어나면 이탈(m)
        self.back_on_route = back_on_route  # 이만큼 안으로 들어오면 복귀(m). off_route 보다 작게 둬서 경계에서 떨림 방지
        self.turn_ahead = turn_ahead        # 회전 지점 몇 m 전부터 미리 좌/우회전 안내할지
        self.dwell = dwell                  # 같은 판단이 이 시간(초) 유지돼야 명령을 바꿈 (센서 흔들림 방지)
        self.idx = 1                        # 지금 향하고 있는 웨이포인트
        self.off = False
        self.cmd = None
        self._cand, self._cand_t = None, 0.0

    def remaining(self, pos):
        d = math.dist(pos, self.wp[self.idx])
        return d + sum(math.dist(self.wp[i], self.wp[i + 1]) for i in range(self.idx, len(self.wp) - 1))

    def _decide(self, pos, heading):
        last = len(self.wp) - 1
        while self.idx < last and (
            math.dist(pos, self.wp[self.idx]) < self.reach
            # 회전 안내를 듣고 모퉁이 조금 전에 미리 돌았으면 이미 다음 구간으로 들어선 걸로 봄.
            # 이렇게 안 하면 모퉁이를 향하라고 반대쪽 회전 안내가 나가서 지그재그가 됨
            or (math.dist(pos, self.wp[self.idx]) < self.turn_ahead
                and abs(ang_diff(bearing(self.wp[self.idx], self.wp[self.idx + 1]), heading)) < 45)
        ):
            self.idx += 1
        if self.idx == last and math.dist(pos, self.wp[last]) < self.reach:
            return "ARRIVED"

        xt = cross_track(pos, self.wp[self.idx - 1], self.wp[self.idx])
        if self.off:
            if xt > self.back_on_route:
                return "OFF_ROUTE"
            if self.cmd == "OFF_ROUTE":
                return "ON_ROUTE"  # 복귀 알림 한 번 보낸 뒤 다음 판단부터 방향 안내
        elif xt > self.off_route:
            return "OFF_ROUTE"

        diff = ang_diff(bearing(pos, self.wp[self.idx]), heading)
        if abs(diff) > 135:
            return "UTURN"
        if diff > 45:
            return "RIGHT"
        if diff < -45:
            return "LEFT"
        # 올바른 방향으로 걷는 중: 다음 회전 지점이 가까우면 미리 안내
        if self.idx < last and math.dist(pos, self.wp[self.idx]) < self.turn_ahead:
            turn = ang_diff(bearing(self.wp[self.idx], self.wp[self.idx + 1]),
                            bearing(self.wp[self.idx - 1], self.wp[self.idx]))
            if turn > 45:
                return "RIGHT"
            if turn < -45:
                return "LEFT"
        return "STRAIGHT"

    def update(self, pos, heading, now):
        """새 명령이 정해지면 그 명령을, 그대로면 None 을 돌려준다."""
        if self.cmd == "ARRIVED":
            return None
        cand = self._decide(pos, heading)
        if cand != self._cand:
            self._cand, self._cand_t = cand, now
        urgent = cand in ("ARRIVED", "ON_ROUTE") or self.cmd is None  # 시작, 도착, 복귀는 바로 알림
        if cand == self.cmd or (not urgent and now - self._cand_t < self.dwell):
            return None
        self.cmd = cand
        self.off = cand == "OFF_ROUTE"
        return cand
