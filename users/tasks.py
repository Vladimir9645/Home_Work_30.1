from datetime import timedelta

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.utils import timezone

from config import settings


@shared_task
def block_inactive_users():
    """Блокирует пользователей, не заходивших более месяца."""
    month_ago = timezone.now() - timedelta(days=30)
    users = get_user_model().objects.filter(
        last_login__lt=month_ago,
        is_active=True,
    )
    emails = list(users.exclude(email='').values_list('email', flat=True))
    count = users.update(is_active=False)

    if emails:
        send_mail(
            subject='Ваш аккаунт заблокирован',
            message=('Вы не заходили в систему более месяца, '
                     'поэтому аккаунт был заблокирован. '
                     'Обратитесь к администратору для восстановления.'),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=emails,
        )
    return f'заблокировано пользователей: {count}'
