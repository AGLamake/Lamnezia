from django.urls import path

from apps.cascade.rule_views import (
    ExitCheckView,
    ExitLimitsView,
    ExitListView,
    RuleDeleteView,
    RuleFormView,
    RuleMoveView,
)
from apps.cascade.views import (
    CascadeInstallView,
    CascadeRemoveView,
    CascadeUpdateView,
    ExitCreateView,
    ExitImportView,
    ExitPlaceView,
    ExitProxyView,
    ExitRemoveView,
    RuAddressesView,
    RulesCopyView,
    WarpRenewView,
    WarpView,
)

app_name = "cascade"

urlpatterns = [
    path("exits/", ExitListView.as_view(), name="exits"),
    path("exits/<int:exit_id>/check/", ExitCheckView.as_view(), name="exit-check"),
    path("exits/<int:exit_id>/limits/", ExitLimitsView.as_view(), name="exit-limits"),
    path("<int:pk>/rules/add/", RuleFormView.as_view(), name="rule-add"),
    path("<int:pk>/rules/<int:rule_id>/", RuleFormView.as_view(), name="rule-edit"),
    path("<int:pk>/rules/<int:rule_id>/move/", RuleMoveView.as_view(), name="rule-move"),
    path("<int:pk>/rules/<int:rule_id>/delete/", RuleDeleteView.as_view(), name="rule-delete"),
    path("<int:pk>/rules/copy/", RulesCopyView.as_view(), name="rules-copy"),
    path("<int:pk>/ru-addresses/", RuAddressesView.as_view(), name="ru-addresses"),
    path("<int:pk>/install/", CascadeInstallView.as_view(), name="install"),
    path("<int:pk>/update/", CascadeUpdateView.as_view(), name="update"),
    path("<int:pk>/remove/", CascadeRemoveView.as_view(), name="remove"),
    path("<int:pk>/exits/add/", ExitCreateView.as_view(), name="exit-add"),
    path("<int:pk>/exits/import/", ExitImportView.as_view(), name="exit-import"),
    path("<int:pk>/exits/proxy/", ExitProxyView.as_view(), name="exit-proxy"),
    path("<int:pk>/exits/warp/", WarpView.as_view(), name="warp"),
    path("<int:pk>/exits/warp/renew/", WarpRenewView.as_view(), name="warp-renew"),
    path("<int:pk>/exits/<int:exit_id>/place/", ExitPlaceView.as_view(), name="exit-place"),
    path("<int:pk>/exits/<int:exit_id>/remove/", ExitRemoveView.as_view(), name="exit-remove"),
]
