from django.contrib import admin

from .models import Document


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ['original_name', 'uploaded_at']
    search_fields = ['original_name']
    readonly_fields = ['id', 'file', 'original_name', 'sha256', 'uploaded_at']

    def has_add_permission(self, request):
        return False
