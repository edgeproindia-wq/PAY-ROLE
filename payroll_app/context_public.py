"""Public contact details for the website footer. The values come from settings (which read environment variables),
so the numbers are kept in one place and not typed into templates."""
import re

from django.conf import settings


def public_contact(request):
    phone = getattr(settings, 'PUBLIC_CONTACT_PHONE', '') or ''
    digits = re.sub(r'\D', '', phone)
    return {'public_contact_email': getattr(settings, 'PUBLIC_CONTACT_EMAIL', ''),
            'public_contact_phone': phone,
            'public_contact_tel': ('+' + digits) if digits else '',
            'public_contact_wa': digits}
