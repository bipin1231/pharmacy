from rest_framework.routers import SimpleRouter

from .views import BatchViewSet, StockMovementViewSet

router = SimpleRouter()
router.register("inventory/batches", BatchViewSet, basename="batch")
router.register("inventory/movements", StockMovementViewSet, basename="movement")

urlpatterns = router.urls
