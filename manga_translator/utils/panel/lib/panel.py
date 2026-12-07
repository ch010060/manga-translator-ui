import math
import cv2 as cv
import numpy as np

from .segment import Segment
from .debug import Debug


class Panel:

	@staticmethod
	def from_xyrb(page, x, y, r, b):
		return Panel(page, xywh = [x, y, r - x, b - y])

	def __init__(self, page, xywh = None, polygon = None, splittable = True):
		self.page = page

		if xywh is None and polygon is None:
			raise Exception('Fatal error: no parameter to define Panel boundaries')

		if xywh is None:
			xywh = cv.boundingRect(polygon)

		self.x = xywh[0]  # panel's left edge
		self.y = xywh[1]  # panel's top edge
		self.r = self.x + xywh[2]  # panel's right edge
		self.b = self.y + xywh[3]  # panel's bottom edge

		self.polygon = polygon
		self.splittable = splittable
		self.segments = None
		self.coverage = None

	def w(self):
		return self.r - self.x

	def h(self):
		return self.b - self.y

	def diagonal(self):
		return Segment((self.x, self.y), (self.r, self.b))

	def wt(self):
		return self.w() / 10
		# wt = width threshold (under which two edge coordinates are considered equal)

	def ht(self):
		return self.h() / 10
		# ht = height threshold

	def to_xywh(self):
		return [self.x, self.y, self.w(), self.h()]

	def __eq__(self, other):
		return all(
			[
				abs(self.x - other.x) < self.wt(),
				abs(self.y - other.y) < self.ht(),
				abs(self.r - other.r) < self.wt(),
				abs(self.b - other.b) < self.ht(),
			]
		)

	def __lt__(self, other):
		# panel is above other
		if other.y >= self.b - self.ht() and other.y >= self.y - self.ht():
			return True

		# panel is below other
		if self.y >= other.b - self.ht() and self.y >= other.y - self.ht():
			return False

		# panel is left from other
		if other.x >= self.r - self.wt() and other.x >= self.x - self.wt():
			return True if self.page.numbering == 'ltr' else False

		# panel is right from other
		if self.x >= other.r - self.wt() and self.x >= other.x - self.wt():
			return False if self.page.numbering == 'ltr' else True

		return True  # should not happen, TODO: raise an exception?

	def __le__(self, other):
		return self.__lt__(other)

	def __gt__(self, other):
		return not self.__lt__(other)

	def __ge__(self, other):
		return self.__gt__(other)

	def area(self):
		return self.w() * self.h()

	def __str__(self):
		return f"{self.x}x{self.y}-{self.r}x{self.b}"

	def __hash__(self):
		return hash(self.__str__())

	def is_small(self, extra_ratio = 1):
		return any(
			[
				self.w() < self.page.img_size[0] * self.page.small_panel_ratio * extra_ratio,
				self.h() < self.page.img_size[1] * self.page.small_panel_ratio * extra_ratio,
			]
		)

	def is_very_small(self):
		return self.is_small(1 / 10)

	def overlap_panel(self, other):
		if self.x > other.r or other.x > self.r:  # panels are left and right from one another
			return None
		if self.y > other.b or other.y > self.b:  # panels are above and below one another
			return None

		# if we're here, panels overlap at least a bit
		x = max(self.x, other.x)
		y = max(self.y, other.y)
		r = min(self.r, other.r)
		b = min(self.b, other.b)

		return Panel(self.page, [x, y, r - x, b - y])

	def overlap_area(self, other):
		opanel = self.overlap_panel(other)
		if opanel is None:
			return 0

		return opanel.area()

	def overlaps(self, other):
		opanel = self.overlap_panel(other)
		if opanel is None:
			return False

		area_ratio = 0.1
		smallest_panel_area = min(self.area(), other.area())

		if smallest_panel_area == 0:  # probably a horizontal or vertical segment
			return True

		return opanel.area() / smallest_panel_area > area_ratio

	def contains(self, other):
		o_panel = self.overlap_panel(other)
		if not o_panel:
			return False

		# self contains other if their overlapping area is more than 50% of other's area
		return o_panel.area() / other.area() > 0.50

	def same_row(self, other):
		above, below = sorted([self, other], key = lambda p: p.y)

		if below.y > above.b:  # stricly above
			return False

		if below.b < above.b:  # contained
			return True

		# intersect
		intersection_y = min(above.b, below.b) - below.y
		min_h = min(above.h(), below.h())
		return min_h == 0 or intersection_y / min_h >= 1 / 3

	def same_col(self, other):
		left, right = sorted([self, other], key = lambda p: p.x)

		if right.x > left.r:  # stricly left
			return False

		if right.r < left.r:  # contained
			return True

		# intersect
		intersection_x = min(left.r, right.r) - right.x
		min_w =  min(left.w(), right.w())
		return min_w == 0 or intersection_x / min_w >= 1 / 3

	def find_top_panel(self):
		all_top = list(filter(lambda p: p.b <= self.y and p.same_col(self), self.page.panels))
		return max(all_top, key = lambda p: p.b) if all_top else None

	def find_bottom_panel(self):
		all_bottom = list(filter(lambda p: p.y >= self.b and p.same_col(self), self.page.panels))
		return min(all_bottom, key = lambda p: p.y) if all_bottom else None

	def find_all_left_panels(self):
		return list(filter(lambda p: p.r <= self.x and p.same_row(self), self.page.panels))

	def find_left_panel(self):
		all_left = self.find_all_left_panels()
		return max(all_left, key = lambda p: p.r) if all_left else None

	def find_all_right_panels(self):
		return list(filter(lambda p: p.x >= self.r and p.same_row(self), self.page.panels))

	def find_right_panel(self):
		all_right = self.find_all_right_panels()
		return min(all_right, key = lambda p: p.x) if all_right else None

	def find_neighbour_panel(self, d):
		return {
			'x': self.find_left_panel,
			'y': self.find_top_panel,
			'r': self.find_right_panel,
			'b': self.find_bottom_panel,
		}[d]()

	def group_with(self, other):
		min_x = min(self.x, other.x)
		min_y = min(self.y, other.y)
		max_r = max(self.r, other.r)
		max_b = max(self.b, other.b)
		return Panel(self.page, [min_x, min_y, max_r - min_x, max_b - min_y])

	def merge(self, other):
		possible_panels = [self]

		# expand self in all four directions where other is
		if other.x < self.x:
			possible_panels.append(Panel.from_xyrb(self.page, other.x, self.y, self.r, self.b))

		if other.r > self.r:
			for pp in possible_panels.copy():
				possible_panels.append(Panel.from_xyrb(self.page, pp.x, pp.y, other.r, pp.b))

		if other.y < self.y:
			for pp in possible_panels.copy():
				possible_panels.append(Panel.from_xyrb(self.page, pp.x, other.y, pp.r, pp.b))

		if other.b > self.b:
			for pp in possible_panels.copy():
				possible_panels.append(Panel.from_xyrb(self.page, pp.x, pp.y, pp.r, other.b))

		# don't take a merged panel that bumps into other panels on page
		other_panels = [p for p in self.page.panels if p not in [self, other]]
		possible_panels = list(filter(lambda p: not p.bumps_into(other_panels), possible_panels))

		# take the largest merged panel
		return max(possible_panels, key = lambda p: p.area()) if len(possible_panels) > 0 else self

	def is_close(self, other):
		c1x = self.x + self.w() / 2
		c1y = self.y + self.h() / 2
		c2x = other.x + other.w() / 2
		c2y = other.y + other.h() / 2

		return all(
			[
				abs(c1x - c2x) <= (self.w() + other.w()) * 0.75,
				abs(c1y - c2y) <= (self.h() + other.h()) * 0.75,
			]
		)

	def bumps_into(self, other_panels):
		for other in other_panels:
			if other == self:
				continue
			if self.overlaps(other):
				return True

		return False

	def contains_segment(self, segment):
		other = Panel.from_xyrb(None, *segment.to_xyrb())
		return self.overlaps(other)

	def get_segments(self):
		if self.segments is not None:
			return self.segments

		self.segments = list(filter(lambda s: self.contains_segment(s), self.page.segments))

		return self.segments

	def split(self):
		if self.splittable is False:
			return None

		split = self._cached_split()

		if split is None:
			self.splittable = False

		return split

	def _cached_split(self):
		if self.polygon is None:
			return None

		if self.is_small(extra_ratio = 2):  # panel should be splittable in two non-small subpanels
			return None

		min_hops = 3
		max_dist_x = int(self.w() / 3)
		max_dist_y = int(self.h() / 3)
		max_diagonal = math.sqrt(max_dist_x**2 + max_dist_y**2)
		dots_along_lines_dist = max_diagonal / 5
		min_dist_between_dots_x = max_dist_x / 10
		min_dist_between_dots_y = max_dist_y / 10

		# Compose modified polygon to optimise splits
		original_polygon = np.copy(self.polygon)
		poly_dots = []
		intermediary_dots = []
		extra_dots = []
		orig_len = len(original_polygon)

		for i in range(orig_len):
			j = (i + 1) % orig_len
			dot1 = (int(original_polygon[i][0][0]), int(original_polygon[i][0][1]))
			dot2 = (int(original_polygon[j][0][0]), int(original_polygon[j][0][1]))
			seg = Segment(dot1, dot2)

			# merge nearby dots together
			if seg._adx < min_dist_between_dots_x and seg._ady < min_dist_between_dots_y:
				original_polygon[j][0] = seg.center()
				continue

			poly_dots.append(dot1)

			# Add dots on *long* edges, by projecting other polygon dots on this segment
			add_dots = []

			# should be splittable in [dot1, dot1b(?), projected_dot3, dot2b(?), dot2]
			if seg._dist < dots_along_lines_dist * 2:
				continue

			for k, dot3 in enumerate(original_polygon):
				if abs(k - i) < min_hops:
					continue

				projected_dot3 = seg.projected_point(dot3)

				# Segment should be able to contain projected_dot3
				if not seg.may_contain(projected_dot3):
					continue

				# dot3 should be close to current segment − distance(dot3, projected_dot3) should be short
				d3x = int(dot3[0][0]) - projected_dot3[0]
				d3y = int(dot3[0][1]) - projected_dot3[1]
				if (d3x if d3x >= 0 else -d3x) > max_dist_x or (d3y if d3y >= 0 else -d3y) > max_dist_y:
					continue

				# append dot3 as intermediary dot on segment(dot1, dot2)
				add_dots.append(projected_dot3)
				intermediary_dots.append(projected_dot3)

			# Add also a dot near each end of the segment (provoke segment matching)
			alpha_x = math.acos(seg._dx / seg._dist)
			alpha_y = math.asin(seg._dy / seg._dist)
			dist_x = int(math.cos(alpha_x) * dots_along_lines_dist)
			dist_y = int(math.sin(alpha_y) * dots_along_lines_dist)

			dot1b = (dot1[0] + dist_x, dot1[1] + dist_y)
			add_dots.append(dot1b)
			extra_dots.append(dot1b)

			dot2b = (dot2[0] - dist_x, dot2[1] - dist_y)
			add_dots.append(dot2b)
			extra_dots.append(dot2b)

			d1x, d1y = dot1
			for dot in sorted(add_dots, key = lambda dot: math.hypot(dot[0] - d1x, dot[1] - d1y)):
				poly_dots.append(dot)

		# Re-merge nearby dots together
		orig_dots = [list(d) for d in poly_dots]
		final_dots = []
		n_orig = len(orig_dots)

		for i in range(n_orig):
			j = (i + 1) % n_orig
			dot1 = (orig_dots[i][0], orig_dots[i][1])
			dot2 = (orig_dots[j][0], orig_dots[j][1])
			seg = Segment(dot1, dot2)

			# merge nearby dots together
			if seg._adx < min_dist_between_dots_x and seg._ady < min_dist_between_dots_y:
				intermediary_dots = [dot for dot in intermediary_dots if dot not in (dot1, dot2)]
				extra_dots = [dot for dot in extra_dots if dot not in (dot1, dot2)]
				cx, cy = seg.center()
				orig_dots[j][0] = cx
				orig_dots[j][1] = cy
				continue

			final_dots.append(dot1)

		if final_dots:
			polygon = np.array(final_dots, dtype = int).reshape(-1, 1, 2)
		else:
			polygon = np.ndarray(shape = (0, 1, 2), dtype = int)

		Debug.draw_polygon(polygon)
		Debug.draw_dots(intermediary_dots, Debug.colours['red'])
		Debug.draw_dots(extra_dots, Debug.colours['yellow'])
		Debug.add_image(f"Composed polygon {self} ({len(polygon)} dots, {len(intermediary_dots)} intermediary)")

		# Find dots nearby one another
		n_poly = len(final_dots)
		if n_poly <= min_hops:
			return None

		xs = [d[0] for d in final_dots]
		ys = [d[1] for d in final_dots]
		nearby_dots = []

		for i in range(n_poly - min_hops):
			xi = xs[i]
			yi = ys[i]
			for j in range(i + min_hops, n_poly):
				dx = xi - xs[j]
				if (dx if dx >= 0 else -dx) <= max_dist_x:
					dy = yi - ys[j]
					if (dy if dy >= 0 else -dy) <= max_dist_y:
						nearby_dots.append((i, j))

		if not nearby_dots:
			return None

		Debug.draw_nearby_dots(polygon, nearby_dots)
		Debug.add_image(f"Nearby dots ({len(nearby_dots)})")

		# Precompute prefix/suffix min/max to filter invalid splits in O(1) before slicing polygons
		pref_min_x = [0] * n_poly
		pref_max_x = [0] * n_poly
		pref_min_y = [0] * n_poly
		pref_max_y = [0] * n_poly
		mnx = mxx = xs[0]
		mny = mxy = ys[0]
		for idx in range(n_poly):
			vx, vy = xs[idx], ys[idx]
			if vx < mnx: mnx = vx
			elif vx > mxx: mxx = vx
			if vy < mny: mny = vy
			elif vy > mxy: mxy = vy
			pref_min_x[idx] = mnx
			pref_max_x[idx] = mxx
			pref_min_y[idx] = mny
			pref_max_y[idx] = mxy

		suff_min_x = [0] * n_poly
		suff_max_x = [0] * n_poly
		suff_min_y = [0] * n_poly
		suff_max_y = [0] * n_poly
		mnx = mxx = xs[-1]
		mny = mxy = ys[-1]
		for idx in range(n_poly - 1, -1, -1):
			vx, vy = xs[idx], ys[idx]
			if vx < mnx: mnx = vx
			elif vx > mxx: mxx = vx
			if vy < mny: mny = vy
			elif vy > mxy: mxy = vy
			suff_min_x[idx] = mnx
			suff_max_x[idx] = mxx
			suff_min_y[idx] = mny
			suff_max_y[idx] = mxy

		min_panel_w = self.page.img_size[0] * self.page.small_panel_ratio
		min_panel_h = self.page.img_size[1] * self.page.small_panel_ratio
		sx, sy, sr, sb = self.x, self.y, self.r, self.b
		xs_arr = polygon[:, 0, 0]
		ys_arr = polygon[:, 0, 1]

		splits = []
		for d0, d1 in nearby_dots:
			poly1len = n_poly - d1 + d0
			poly2len = d1 - d0

			# A panel should have at least three edges
			if poly1len <= 2 or poly2len <= 2:
				continue

			# Exact cv.boundingRect equivalents for integer polygons: r = max_x + 1, b = max_y + 1
			if d1 + 1 < n_poly:
				a, b = pref_min_x[d0], suff_min_x[d1 + 1]
				x1 = a if a < b else b
				a, b = pref_max_x[d0], suff_max_x[d1 + 1]
				r1 = (a if a > b else b) + 1
				a, b = pref_min_y[d0], suff_min_y[d1 + 1]
				y1 = a if a < b else b
				a, b = pref_max_y[d0], suff_max_y[d1 + 1]
				b1 = (a if a > b else b) + 1
			else:
				x1 = pref_min_x[d0]
				r1 = pref_max_x[d0] + 1
				y1 = pref_min_y[d0]
				b1 = pref_max_y[d0] + 1

			w1 = r1 - x1
			h1 = b1 - y1
			if w1 < min_panel_w or h1 < min_panel_h:
				continue

			s2x = xs_arr[d0 + 1:d1 + 1]
			s2y = ys_arr[d0 + 1:d1 + 1]
			x2 = int(s2x.min())
			r2 = int(s2x.max()) + 1
			y2 = int(s2y.min())
			b2 = int(s2y.max()) + 1
			w2 = r2 - x2
			h2 = b2 - y2
			if w2 < min_panel_w or h2 < min_panel_h:
				continue

			wt1, ht1 = w1 / 10, h1 / 10
			if abs(x1 - sx) < wt1 and abs(y1 - sy) < ht1 and abs(r1 - sr) < wt1 and abs(b1 - sb) < ht1:
				continue

			wt2, ht2 = w2 / 10, h2 / 10
			if abs(x2 - sx) < wt2 and abs(y2 - sy) < ht2 and abs(r2 - sr) < wt2 and abs(b2 - sb) < ht2:
				continue

			if not (x1 > r2 or x2 > r1 or y1 > b2 or y2 > b1):
				ox = x1 if x1 > x2 else x2
				oy = y1 if y1 > y2 else y2
				or_ = r1 if r1 < r2 else r2
				ob = b1 if b1 < b2 else b2
				a1 = w1 * h1
				a2 = w2 * h2
				min_area = a1 if a1 < a2 else a2
				if min_area == 0 or ((or_ - ox) * (ob - oy)) / min_area > 0.1:
					continue

			if d1 + 1 < n_poly:
				poly1 = np.concatenate((polygon[:d0 + 1], polygon[d1 + 1:]), axis = 0)
			else:
				poly1 = polygon[:d0 + 1].copy()
			poly2 = polygon[d0 + 1:d1 + 1].copy()

			panel1 = Panel(self.page, xywh = [x1, y1, w1, h1], polygon = poly1)
			panel2 = Panel(self.page, xywh = [x2, y2, w2, h2], polygon = poly2)

			split_segment = Segment.along_polygon(polygon, d0, d1)
			split = Split(self, panel1, panel2, split_segment)
			if split not in splits:
				splits.append(split)

		Debug.draw_segments([split.segment for split in splits], Debug.colours['red'], size = 2)
		Debug.add_image(f"Splits ({len(splits)})")

		splits = list(filter(lambda split: split.segments_coverage() > 50 / 100, splits))

		if len(splits) == 0:
			return None

		# return the split that best matches segments (~panel edges)
		best_split = max(splits, key = lambda split: split.covered_dist)

		return best_split


class Split:

	def __init__(self, panel, subpanel1, subpanel2, split_segment):
		self.panel = panel
		self.subpanels = [subpanel1, subpanel2]
		self.segment = split_segment

		self.matching_segments = self.segment.intersect_all(self.panel.get_segments())
		self.covered_dist = sum(map(lambda s: s.dist(), self.matching_segments))

	def __eq__(self, other):
		return self.segment == other.segment

	def segments_coverage(self):
		segment_dist = self.segment.dist()
		return self.covered_dist / segment_dist if segment_dist else 0
