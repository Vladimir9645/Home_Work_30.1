from celery import shared_task
from django.core.mail import send_mail

from config import settings
from .models import Course


@shared_task
def send_course_update_email(course_id):
    """Рассылает письма подписчикам курса об обновлении материалов."""
    course = Course.objects.filter(pk=course_id).first()
    if course is None:
        return 'курс не найден'

    subscriber_emails = list(
        course.subscriptions.exclude(user__email='').values_list('user__email', flat=True)
    )
    if not subscriber_emails:
        return 'подписчики не найдены'

    send_mail(
        subject=f'Обновление курса: {course.title}',
        message=f'Курс «{course.title}» обновлён. Загляните и посмотрите новые материалы!',
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=subscriber_emails,
        fail_silently=False,
    )
    return f'письма отправлены: {len(subscriber_emails)}'
