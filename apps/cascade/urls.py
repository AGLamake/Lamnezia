from django.urls import path

from apps.cascade.views import CascadeInstallView, CascadeRemoveView, CascadeUpdateView

app_name = "cascade"

urlpatterns = [
    path("<int:pk>/install/", CascadeInstallView.as_view(), name="install"),
    path("<int:pk>/update/", CascadeUpdateView.as_view(), name="update"),
    path("<int:pk>/remove/", CascadeRemoveView.as_view(), name="remove"),
]
