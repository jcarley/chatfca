from django.contrib import admin, messages

from .jobs import queue_document
from .models import Document


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ['original_name', 'status', 'created_at', 'updated_at']
    list_filter = ['status']
    search_fields = ['original_name']
    readonly_fields = [
        'id',
        'file',
        'original_name',
        'sha256',
        'status',
        'error',
        'created_at',
        'updated_at',
        'content',
    ]
    actions = ['process_again']

    def get_queryset(self, request):
        # Don't load every document's full text for the list page.
        return super().get_queryset(request).defer('content')

    def has_add_permission(self, request):
        return False

    @admin.action(description='Process again', permissions=['change'])
    def process_again(self, request, queryset):
        queued = failed = 0
        for document in queryset:
            document.set_status(Document.Status.PENDING)
            if queue_document(document):
                queued += 1
            else:
                failed += 1
        if queued:
            self.message_user(request, f'{queued} document(s) queued.')
        if failed:
            self.message_user(
                request,
                f'{failed} document(s) could not be queued. Is Prefect running?',
                messages.ERROR,
            )
