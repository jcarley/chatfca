from django.urls import path

from . import views

app_name = 'ingestion'

urlpatterns = [
    path('documents/', views.documents, name='documents'),
    path('documents/<uuid:pk>/delete/', views.delete_document, name='delete_document'),
]
