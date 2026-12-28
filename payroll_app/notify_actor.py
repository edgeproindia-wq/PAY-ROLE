"""A notification is for the OTHER login, never for the person who did the thing.

When someone is signed in and does something that creates a notification (a leave decision, a released payslip, an
announcement, a submitted claim), that same person is not told about their own action. Everyone else who should hear
about it still does. Notifications made with nobody signed in (a scheduled job, the biometric sync) are not touched.
"""
import contextlib
import contextvars

from django.db import models

_request = contextvars.ContextVar('np_notify_request', default=None)
_forced = contextvars.ContextVar('np_notify_actor', default=None)


def current_actor_id():
    """The id of the signed-in person whose request is running, or None."""
    forced = _forced.get()
    if forced is not None:
        return forced
    request = _request.get()
    user = getattr(request, 'user', None) if request is not None else None
    return user.pk if user is not None and getattr(user, 'is_authenticated', False) else None


@contextlib.contextmanager
def acting_as(user):
    """For scripts and tests: treat this user as the person doing the action."""
    token = _forced.set(getattr(user, 'pk', user))
    try:
        yield
    finally:
        _forced.reset(token)


class NotifyActorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request.set(request)
        try:
            return self.get_response(request)
        finally:
            _request.reset(token)


class ActorAwareManager(models.Manager):
    """Leaves out the notification addressed to the person who is doing the action right now."""

    def _others(self, objs):
        aid = current_actor_id()
        objs = list(objs)
        if aid is None:
            return objs
        return [o for o in objs if o.recipient_id != aid]

    def bulk_create(self, objs, *args, **kwargs):
        return super().bulk_create(self._others(objs), *args, **kwargs)

    def create(self, **kwargs):
        recipient = kwargs.get('recipient')
        rid = kwargs.get('recipient_id') or getattr(recipient, 'pk', None)
        aid = current_actor_id()
        if aid is not None and rid == aid:
            return self.model(**kwargs)                  # not saved: the person does not need to hear about their own action
        return super().create(**kwargs)
