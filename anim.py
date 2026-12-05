"""
Small animation engine, no Tk in here so it can be tested on its own.

Build an animation out of pieces and hand it to an Animator:

	anim = Seq(
		Par(Tween(sprite, {"x": 300, "y": 200}, 0.5), Tween(other, {"h": 120}, 0.5)),
		Wait(0.2),
		Call(lambda: print("landed")),
		Lazy(lambda: Tween(sprite, {"x": 0}, 0.3)),   # built when it is reached, so it can look at state
	)
	animator.run(anim)

Time is passed in by the caller (Animator.update(now)), nothing here reads a clock,
so tests can step time by hand.
"""


def linear(t):
	return t


def ease_out(t):
	return 1 - (1 - t) ** 3


def ease_in_out(t):
	return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


class Anim:
	def start(self, now):
		pass

	def update(self, now):
		"""Advance to `now`. Returns True once finished."""
		return True


class Wait(Anim):
	def __init__(self, duration):
		self.duration = duration

	def start(self, now):
		self.t0 = now

	def update(self, now):
		return now - self.t0 >= self.duration


class Tween(Anim):
	"""Move numeric attributes of obj towards the target values."""

	def __init__(self, obj, props, duration, ease=ease_in_out):
		self.obj, self.props, self.duration, self.ease = obj, props, duration, ease

	def start(self, now):
		self.t0 = now
		self.src = {k: getattr(self.obj, k) for k in self.props}

	def update(self, now):
		p = 1.0 if self.duration <= 0 else min(1.0, (now - self.t0) / self.duration)
		e = self.ease(p)
		for k, dst in self.props.items():
			setattr(self.obj, k, self.src[k] + (dst - self.src[k]) * e)
		return p >= 1.0


class Call(Anim):
	"""Run a function the moment it is reached."""

	def __init__(self, fn):
		self.fn = fn

	def start(self, now):
		self.fn()


class Lazy(Anim):
	"""Build the real animation when it is reached, from whatever the state is by then."""

	def __init__(self, factory):
		self.factory = factory

	def start(self, now):
		self.inner = self.factory()
		self.inner.start(now)

	def update(self, now):
		return self.inner.update(now)


class Seq(Anim):
	def __init__(self, *items):
		self.items = list(items)

	def start(self, now):
		self.i = 0
		if self.items:
			self.items[0].start(now)

	def update(self, now):
		while self.i < len(self.items):
			if not self.items[self.i].update(now):
				return False
			self.i += 1
			if self.i < len(self.items):
				self.items[self.i].start(now)
		return True


class Par(Anim):
	def __init__(self, *items):
		self.items = list(items)

	def start(self, now):
		self.live = list(self.items)
		for a in self.live:
			a.start(now)

	def update(self, now):
		self.live = [a for a in self.live if not a.update(now)]
		return not self.live


class Animator:
	"""Runs animations on its own clock. `speed` scales that clock (2.0 = everything twice as fast, 0.5 = half),
	so every Wait, Tween and flight in every animation follows it without knowing about it."""

	def __init__(self):
		self._pending = []
		self._live = []
		self.speed = 1.0
		self._clock = 0.0
		self._last = None

	@property
	def busy(self):
		return bool(self._pending or self._live)

	def run(self, anim):
		self._pending.append(anim)

	def update(self, now):
		if self._last is not None:
			self._clock += max(0.0, now - self._last) * self.speed
		self._last = now
		for a in self._pending:
			a.start(self._clock)
		self._live += self._pending
		self._pending = []
		self._live = [a for a in self._live if not a.update(self._clock)]
