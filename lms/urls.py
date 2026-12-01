from django.urls import path
from rest_framework.routers import DefaultRouter
from .views import (
    CourseViewSet,
    LessonListApiView,
    LessonDetailApiView,
    index, SubscriptionAPIView,
    PaymentCreateAPIView, PaymentStatusAPIView
)

router = DefaultRouter()
router.register('courses', CourseViewSet, basename='courses')

urlpatterns = [
                  path('', index, name='index'),
                  path('lessons/', LessonListApiView.as_view(), name='lesson-list'),
                  path('lessons/<int:pk>/', LessonDetailApiView.as_view(), name='lesson-detail'),
                  path('subscriptions/', SubscriptionAPIView.as_view(), name='subscription'),
                  path('payments/create/', PaymentCreateAPIView.as_view(), name='payment-create'),
                  path('payments/<int:pk>/status/', PaymentStatusAPIView.as_view(), name='payment-status'),
              ] + router.urls
