from rest_framework.routers import SimpleRouter

from .views import CategoryViewSet, MedicineViewSet

router = SimpleRouter()
router.register("categories", CategoryViewSet, basename="category")
router.register("medicines", MedicineViewSet, basename="medicine")

urlpatterns = router.urls
