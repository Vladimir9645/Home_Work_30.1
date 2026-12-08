from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, generics
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

import drf_yasg.openapi as openapi
from drf_yasg.utils import swagger_auto_schema

from users.models import Payment
from users.permissions import IsModer, IsOwner
from lms.paginators import LmsPagination
from lms.services.stripe_service import (
    create_stripe_product,
    create_stripe_price,
    create_stripe_session,
    retrieve_session,
)
from .models import Course, Lesson, Subscription
from .serializers import CourseSerializer, CourseDetailSerializer, LessonSerializer, PaymentSerializer
from datetime import timedelta
from django.utils import timezone
from lms.tasks import send_course_update_email

def index(request):
    return HttpResponse("""
        <h1>LMS API Ready</h1>
        <p>Доступные эндпоинты:</p>
        <ul>
            <li><a href="/admin/">Админка Django</a></li>
            <li><a href="/swagger/">Документация Swagger</a></li>
            <li><a href="/redoc/">Документация Redoc</a></li>
            <li><a href="/api/courses/">Курсы (DRF)</a></li>
            <li><a href="/api/lessons/">Уроки (DRF)</a></li>
        </ul>
    """)


class CourseViewSet(viewsets.ModelViewSet):
    """CRUD курсов с разграничением прав.

    Список и деталь доступны только владельцу курса и модераторам.
    Создание — любому авторизованному пользователю, кроме модератора.
    Удаление — только владельцу, редактирование — владельцу или модератору.
    """
    serializer_class = CourseSerializer
    pagination_class = LmsPagination

    def get_queryset(self):
        if self.request.user.groups.filter(name='moderators').exists():
            return Course.objects.all()
        if self.request.user.is_authenticated:
            return Course.objects.filter(owner=self.request.user)
        return Course.objects.none()

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return CourseDetailSerializer
        return CourseSerializer

    def get_permissions(self):
        if self.action == 'create':
            permission_classes = (IsAuthenticated, ~IsModer)
        elif self.action == 'destroy':
            permission_classes = (IsAuthenticated, IsOwner)
        elif self.action in ('update', 'partial_update'):
            permission_classes = (IsAuthenticated, IsModer | IsOwner)
        else:
            permission_classes = (IsAuthenticated,)
        return [permission() for permission in permission_classes]

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    def perform_update(self, serializer):
        course = serializer.save()
        now = timezone.now()

        last_notified = course.update_notified_at
        if last_notified is None or now - last_notified > timedelta(hours=4):
            send_course_update_email.delay(course.pk)
            course.update_notified_at = now
            course.save(update_fields=['update_notified_at'])


class LessonListApiView(generics.ListCreateAPIView):
    """GET (список) и POST (создание)."""
    serializer_class = LessonSerializer
    pagination_class = LmsPagination

    def get_queryset(self):
        if self.request.user.groups.filter(name='moderators').exists():
            return Lesson.objects.all()
        if self.request.user.is_authenticated:
            return Lesson.objects.filter(owner=self.request.user)
        return Lesson.objects.none()

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated(), (~IsModer)()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class LessonDetailApiView(generics.RetrieveUpdateDestroyAPIView):
    """GET, PUT/PATCH, DELETE одной сущности."""
    serializer_class = LessonSerializer

    def get_queryset(self):
        if self.request.user.groups.filter(name='moderators').exists():
            return Lesson.objects.all()
        return Lesson.objects.filter(owner=self.request.user)

    def get_permissions(self):
        if self.request.method == 'DELETE':
            return [IsAuthenticated(), IsOwner()]
        if self.request.method in ('PUT', 'PATCH'):
            return [IsAuthenticated(), (IsModer | IsOwner)()]
        return [IsAuthenticated()]


SUBSCRIPTION_BODY = openapi.Schema(
    type=openapi.TYPE_OBJECT,
    required=['course_id'],
    properties={
        'course_id': openapi.Schema(
            type=openapi.TYPE_INTEGER, description='ID курса для подписки',
        ),
    },
)


class SubscriptionAPIView(APIView):
    """Подписка/отписка на обновления курса.

    Один и тот же POST-запрос переключает подписку: если пользователь
    ещё не подписан — подписка создаётся, если уже подписан — удаляется.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary='Управление подпиской на курс',
        operation_description='Повторный запрос снимает подписку (toggle).',
        request_body=SUBSCRIPTION_BODY,
        responses={
            200: openapi.Response(
                'Результат переключения подписки',
                openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={'message': openapi.Schema(type=openapi.TYPE_STRING)},
                ),
            ),
            401: 'Не авторизован',
            404: 'Курс не найден',
        },
    )
    def post(self, *args, **kwargs):
        user = self.request.user
        course_id = self.request.data.get('course_id')
        course_item = get_object_or_404(Course, pk=course_id)

        subs_item = Subscription.objects.filter(user=user, course=course_item)
        if subs_item.exists():
            subs_item.delete()
            message = 'подписка удалена'
        else:
            Subscription.objects.create(user=user, course=course_item)
            message = 'подписка добавлена'
        return Response({'message': message})


PAYMENT_BODY = openapi.Schema(
    type=openapi.TYPE_OBJECT,
    required=['paid_course', 'amount', 'payment_method'],
    properties={
        'paid_course': openapi.Schema(type=openapi.TYPE_INTEGER, description='ID оплачиваемого курса'),
        'amount': openapi.Schema(type=openapi.TYPE_STRING, description='Сумма платежа, например "1500.00"'),
        'payment_method': openapi.Schema(
            type=openapi.TYPE_STRING,
            enum=['cash', 'transfer'],
            description='Способ оплаты. Для "transfer" создаётся сессия Stripe и ссылка на оплату',
        ),
    },
)


class PaymentCreateAPIView(generics.CreateAPIView):
    """Создание платежа.

    Для онлайн-оплаты (transfer): создаёт продукт и цену в Stripe,
    затем сессию оплаты и сохраняет ссылку на оплату в платеже.
    В ответе возвращается платеж с полем payment_link.
    """
    queryset = Payment.objects.all()
    serializer_class = PaymentSerializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary='Создание платежа',
        operation_description=(
            'Создаёт запись платежа. Для payment_method="transfer" также '
            'создаёт продукт, цену и сессию в Stripe и сохраняет ссылку на оплату.'
        ),
        request_body=PAYMENT_BODY,
        responses={
            201: 'Платёж создан, поле payment_link содержит ссылку на оплату',
            400: 'Ошибка валидации',
            401: 'Не авторизован',
        },
    )
    def post(self, request, *args, **kwargs):
        return super().post(request, *args, **kwargs)

    def perform_create(self, serializer):
        payment = serializer.save(
            user=self.request.user,
            status='pending',
        )
        course = payment.paid_course

        product_id = create_stripe_product(course)
        price_id = create_stripe_price(product_id, payment.amount)
        session = create_stripe_session(price_id)

        payment.stripe_product_id = product_id
        payment.stripe_price_id = price_id
        payment.stripe_session_id = session['session_id']
        payment.payment_link = session['url']
        payment.save()


class PaymentStatusAPIView(APIView):
    """Проверка статуса платежа по данным Stripe.

    Обращается к Session Retrieve по id сессии, сохраняет
    актуальный статус в модели платежа и возвращает его пользователю.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary='Статус платежа',
        operation_description='Возвращает актуальный статус платежа из Stripe по id сессии.',
        responses={
            200: openapi.Response(
                'Актуальный статус платежа',
                openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'payment_id': openapi.Schema(type=openapi.TYPE_INTEGER),
                        'status': openapi.Schema(type=openapi.TYPE_STRING),
                    },
                ),
            ),
            400: 'Платёж не связан со Stripe',
            401: 'Не авторизован',
            404: 'Платёж не найден',
        },
    )
    def get(self, request, pk):
        payment = get_object_or_404(Payment, pk=pk, user=request.user)
        if not payment.stripe_session_id:
            return Response({'error': 'Платёж не связан со Stripe'}, status=400)
        data = retrieve_session(payment.stripe_session_id)
        payment.status = data['payment_status']
        payment.save()
        return Response({'payment_id': payment.pk, 'status': payment.status})
