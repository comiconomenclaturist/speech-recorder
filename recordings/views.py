from rest_framework import viewsets, mixins, generics
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser
from rest_framework import filters
from django.views.decorators.csrf import csrf_exempt
from django.http import Http404
from django.utils.timezone import now
from django.db import transaction
from dateutil.parser import parse
from psycopg2.extras import DateTimeTZRange
from urllib.parse import urlparse
from calendly.client import Calendly
from calendly.models import CalendlyForm
from speech_recording import settings
from .models import *
from .serializers import *
from .permissions import TypeFormPermission, CalendlyPermission
from .renderers import *


class ProjectsViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = Project.objects.all()
    serializer_class = ProjectSerializer
    renderer_classes = (ProjectXMLRenderer,)

    def get_object(self):
        queryset = self.filter_queryset(self.get_queryset())
        pk = self.kwargs.get("pk")

        if pk == "next":
            obj = queryset.filter(session__startswith__gte=now()).first()
        else:
            try:
                obj = queryset.get(pk=pk)
            except:
                raise Http404

        if obj:
            self.check_object_permissions(self.request, obj)
            return obj

        raise Http404


class SpeakersViewSet(viewsets.GenericViewSet):
    queryset = Project.objects.prefetch_related("speakers")
    serializer_class = SpeakerSerializer
    renderer_classes = (SpeakerXMLRenderer,)

    def retrieve(self, request, *args, **kwargs):
        project = self.get_object()
        speakers = project.speakers.order_by("-is_primary", "pk")
        serializer = self.get_serializer(speakers, many=True)
        return Response(serializer.data)


class ScriptsViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = Script.objects.all()
    serializer_class = ScriptSerializer
    renderer_classes = (ScriptXMLRenderer,)

    def retrieve(self, request, *args, **kwargs):
        pk = kwargs.get(self.lookup_url_kwarg or self.lookup_field)
        if str(pk) == "0":
            return Response(placeholder_script_data())
        return super().retrieve(request, *args, **kwargs)


class CreateProjectView(generics.CreateAPIView):
    permission_classes = [TypeFormPermission | CalendlyPermission]

    @csrf_exempt
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        data = request.data

        if data.get("event") != "invitee.created":
            return Response(status=200)

        payload = data["payload"]
        event = payload["scheduled_event"]

        pk = urlparse(event["event_type"]).path.split("/")[-1]
        calendly_form = CalendlyForm.objects.filter(pk=pk).first()

        if calendly_form is None or payload["rescheduled"]:
            return Response(status=200)

        speaker = Speaker(
            name=" ".join(payload["name"].split()),
            email=payload["email"],
        )
        for answer in payload["questions_and_answers"]:
            if answer["question"] == "Gender":
                speaker.sex = answer["answer"][0]
            elif answer["question"] == "Date of birth (DD/MM/YYYY)":
                speaker.dateOfBirth = parse(answer["answer"], dayfirst=True)
            elif answer["question"] == "Accent":
                speaker.accent = answer["answer"]

        project, _ = Project.objects.get_or_create(
            session=DateTimeTZRange(event["start_time"], event["end_time"]),
            private=calendly_form.private,
        )
        # lock the project row so concurrent webhooks can't both claim a slot
        project = Project.objects.select_for_update().get(pk=project.pk)

        taken = set(project.speakers.values_list("is_primary", flat=True))
        if len(taken) == 2:
            return Response(status=200)

        speaker.is_primary = True not in taken
        speaker.project = project
        speaker.save()

        return Response(status=200)

        # Old code for single participants
        # project.script = (
        #     Script.objects.filter(
        #         project__isnull=True, language=calendly_form.language
        #     )
        #     .exclude(Q(recprompts__recording__gt="") | Q(recprompts__deleted=True))
        #     .first()
        # )
        # project.save()


class CalendlyWebhookView(generics.CreateAPIView):
    permission_classes = [CalendlyPermission]

    @csrf_exempt
    @transaction.atomic
    def post(self, request, *args, **kwargs):

        event = request.data["event"]
        payload = request.data["payload"]

        if event in ("invitee.canceled", "invitee_no_show.created"):
            try:
                project = Project.objects.get(
                    session=DateTimeTZRange(
                        payload["scheduled_event"]["start_time"],
                        payload["scheduled_event"]["end_time"],
                    )
                )
            except Project.DoesNotExist:
                return Response({}, status=200)

            if payload["rescheduled"]:
                client = Calendly(settings.env("CALENDLY_TOKEN"))
                invitee = client.get_resource(payload["new_invitee"])
                event = client.get_resource(invitee["resource"]["event"])

                project.session = DateTimeTZRange(
                    event["resource"]["start_time"], event["resource"]["end_time"]
                )
                project.save()

            elif event == "invitee.canceled":
                if not project.script or not project.script.used:
                    project = Project.objects.get(
                        session__startswith=payload["scheduled_event"]["start_time"]
                    )
                    project.speakers.filter(
                        name=payload["name"], email=payload["email"]
                    ).delete()
                    if not project.speakers.exists():
                        if project.script:
                            project.script = None
                            project.save()
                        project.delete()
                    else:
                        project.speakers.update(is_primary=True)

            elif event == "invitee_no_show.created":
                if project.script:
                    if not project.script.used:
                        project.no_show = True
                        project.script = None
                    else:
                        raise Exception(
                            "Can't mark a project as no_show if there are recordings"
                        )
                else:
                    project.no_show = True
                project.save()

        return Response({}, status=200)


class RecPromptView(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    queryset = RecPrompt.objects.all()
    serializer_class = RecordingSerializer
    parser_classes = (MultiPartParser,)
    search_fields = ["mediaitem"]
    filter_backends = (filters.SearchFilter,)

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("script"):
            try:
                qs = qs.filter(script=self.request.query_params.get("script"))
            except:
                raise Http404
        return qs
