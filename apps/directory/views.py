from django.shortcuts import get_object_or_404, render

from .models import Department


def index(request):
    return render(request, "directory/index.html", {"departments": Department.objects.all()})


def detail(request, slug):
    department = get_object_or_404(Department, slug=slug)
    return render(
        request, "directory/detail.html", {"department": department, "services": department.services.published()}
    )
