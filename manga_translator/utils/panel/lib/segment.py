import math
import numpy as np


class Segment:
	__slots__ = (
		'a', 'b', '_dx', '_dy', '_adx', '_ady', '_dist',
		'_left', '_right', '_top', '_bottom', '_angle', '_angle_deg', '_key',
	)

	def __init__(self, a, b):
		if len(a) != 2 or len(b) != 2:
			raise Exception(f"Creating a segment with more or less than two dots: Segment({a}, {b})")
		ax, ay = int(a[0]), int(a[1])
		bx, by = int(b[0]), int(b[1])
		self.a = (ax, ay)
		self.b = (bx, by)
		dx = bx - ax
		dy = by - ay
		adx = -dx if dx < 0 else dx
		ady = -dy if dy < 0 else dy
		self._dx = dx
		self._dy = dy
		self._adx = adx
		self._ady = ady
		self._dist = math.hypot(dx, dy)
		if ax <= bx:
			self._left, self._right = ax, bx
		else:
			self._left, self._right = bx, ax
		if ay <= by:
			self._top, self._bottom = ay, by
		else:
			self._top, self._bottom = by, ay
		ang = math.atan(ady / adx) if adx != 0 else math.pi / 2
		self._angle = ang
		self._angle_deg = math.degrees(ang)
		self._key = (self.a, self.b) if self.a <= self.b else (self.b, self.a)

	def __str__(self):
		return f"({self.a}, {self.b})"

	def __eq__(self, other):
		return self._key == other._key

	def dist(self):
		return self._dist

	def dist_x(self, keep_sign = False):
		return self._dx if keep_sign else self._adx

	def dist_y(self, keep_sign = False):
		return self._dy if keep_sign else self._ady

	def left(self):
		return self._left

	def top(self):
		return self._top

	def right(self):
		return self._right

	def bottom(self):
		return self._bottom

	def to_xyrb(self):
		return [self._left, self._top, self._right, self._bottom]

	def center(self):
		return (
			int(self._left + self._adx / 2),
			int(self._top + self._ady / 2),
		)

	def may_contain(self, dot):
		x, y = dot[0], dot[1]
		return self._left <= x <= self._right and self._top <= y <= self._bottom

	def intersect(self, other):
		# 添加保护性检查，避免除零和无效数据
		try:
			self_dist = self._dist
			other_dist = other._dist

			# 如果任一线段长度为0，无法计算交集
			if self_dist == 0 or other_dist == 0:
				return None

			# angle too big ?
			angle = abs(self._angle_deg - other._angle_deg)
			if not (angle < 10 or abs(angle - 180) < 10):
				return None

			gutter = (self_dist if self_dist >= other_dist else other_dist) * 0.05

			# segments are apart ?
			if (
				self._right < other._left - gutter
				or self._left > other._right + gutter
				or self._bottom < other._top - gutter
				or self._top > other._bottom + gutter
			):
				return None

			ax, ay = self.a
			abx, aby = self._dx, self._dy
			dot_ab_ab = abx * abx + aby * aby
			if dot_ab_ab == 0:
				return None

			cx, cy = other.a
			t = ((cx - ax) * abx + (cy - ay) * aby) / dot_ab_ab
			pcx = round(ax + t * abx)
			pcy = round(ay + t * aby)
			dist_c_to_ab = math.hypot(pcx - cx, pcy - cy)

			dx, dy = other.b
			t = ((dx - ax) * abx + (dy - ay) * aby) / dot_ab_ab
			pdx = round(ax + t * abx)
			pdy = round(ay + t * aby)
			dist_d_to_ab = math.hypot(pdx - dx, pdy - dy)

			# segments are a bit too far from each other
			if (dist_c_to_ab + dist_d_to_ab) * 0.5 > gutter:
				return None

			# segments overlap, or one contains the other
			sorted_dots = sorted((self.a, self.b, other.a, other.b), key = lambda p: p[0] + p[1])
			return Segment(sorted_dots[1], sorted_dots[2])
		except Exception as e:
			# 捕获任何异常，避免崩溃
			import logging
			logging.warning(f"Segment.intersect error: {e}, self={self}, other={other}")
			return None

	def union(self, other):
		try:
			intersect = self.intersect(other)
			if intersect is None:
				return None

			dots = [tuple(self.a), tuple(self.b), tuple(other.a), tuple(other.b)]
			
			# 检查交集的点是否在dots列表中
			intersect_a = tuple(intersect.a)
			intersect_b = tuple(intersect.b)
			
			if intersect_a not in dots or intersect_b not in dots:
				# 交集点不在原始点列表中，无法计算union
				return None
			
			dots.remove(intersect_a)
			dots.remove(intersect_b)
			
			if len(dots) != 2:
				# 剩余点数不对，无法构造线段
				return None
			
			return Segment(dots[0], dots[1])
		except Exception as e:
			# 捕获任何异常，避免崩溃
			import logging
			logging.warning(f"Segment.union error: {e}, self={self}, other={other}")
			return None

	def angle_with(self, other):
		return abs(self._angle_deg - other._angle_deg)

	def angle_ok_with(self, other):
		angle = abs(self._angle_deg - other._angle_deg)
		return angle < 10 or abs(angle - 180) < 10

	def angle(self):
		return self._angle

	def intersect_all(self, segments):
		segments_match = []
		for segment in segments:
			s3 = self.intersect(segment)
			if s3 is not None:
				segments_match.append(s3)

		return Segment.union_all(segments_match)

	@staticmethod
	def along_polygon(polygon, i, j):
		dot1 = polygon[i][0]
		dot2 = polygon[j][0]
		split_segment = Segment(dot1, dot2)

		while True:
			i = (i - 1) % len(polygon)
			add_segment = Segment(polygon[i][0], polygon[(i + 1) % len(polygon)][0])
			if add_segment.angle_ok_with(split_segment):
				split_segment = Segment(add_segment.a, split_segment.b)
			else:
				break

		while True:
			j = (j + 1) % len(polygon)
			add_segment = Segment(polygon[(j - 1) % len(polygon)][0], polygon[j][0])
			if add_segment.angle_ok_with(split_segment):
				split_segment = Segment(split_segment.a, add_segment.b)
			else:
				break

		return split_segment

	@staticmethod
	def union_all(segments):
		unioned_segments = True
		while unioned_segments:
			unioned_segments = False
			dedup_segments = []
			used = set()
			n = len(segments)
			for i in range(n):
				s1 = segments[i]
				k1 = s1._key
				for j in range(i + 1, n):
					s2 = segments[j]
					k2 = s2._key
					if k2 in used:
						continue

					s3 = s1.union(s2)
					if s3 is not None:
						unioned_segments = True
						dedup_segments.append(s3)
						used.add(k1)
						used.add(k2)
						break

				if k1 not in used:
					dedup_segments.append(s1)

			segments = dedup_segments

		return dedup_segments

	def projected_point(self, p):
		try:
			abx, aby = self._dx, self._dy
			dot_ab_ab = abx * abx + aby * aby
			if dot_ab_ab == 0:
				return self.a

			if len(p) == 1:
				p = p[0]
			ax, ay = self.a
			px, py = float(p[0]), float(p[1])
			t = ((px - ax) * abx + (py - ay) * aby) / dot_ab_ab
			rx = ax + t * abx
			ry = ay + t * aby
			if not (math.isfinite(rx) and math.isfinite(ry)):
				return self.a
			return (round(rx), round(ry))
		except Exception as e:
			import logging
			logging.warning(f"Segment.projected_point error: {e}, self={self}, p={p}")
			return self.a
