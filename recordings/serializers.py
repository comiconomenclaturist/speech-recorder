from rest_framework import serializers
from .models import *


class FormatSerializer(serializers.ModelSerializer):
    channels = serializers.SerializerMethodField()
    sampleRate = serializers.FloatField()

    def get_channels(self, instance):
        return instance.channels.count()

    class Meta:
        model = Format
        fields = (
            "channels",
            "frameSize",
            "sampleRate",
            "bigEndian",
            "sampleSizeInBits",
        )


class RecordingConfigSerializer(serializers.ModelSerializer):
    Format = FormatSerializer()
    captureScope = serializers.SerializerMethodField()
    mode = serializers.SerializerMethodField()
    progressToNextUnrecorded = serializers.BooleanField()

    def get_captureScope(self, instance):
        return instance.get_captureScope_display()

    def get_mode(self, instance):
        return instance.get_mode_display()

    class Meta:
        model = RecordingConfig
        fields = (
            "url",
            "Format",
            "captureScope",
            "mode",
            "preRecDelay",
            "postRecDelay",
            "progressToNextUnrecorded",
        )


class ProjectSerializer(serializers.ModelSerializer):
    recordingMixerName = serializers.SerializerMethodField()
    playbackMixerName = serializers.SerializerMethodField()
    RecordingConfiguration = RecordingConfigSerializer()
    PromptConfiguration = serializers.SerializerMethodField()
    Speakers = serializers.SerializerMethodField()

    def get_recordingMixerName(self, instance):
        if instance.recordingMixerName.interfaceName:
            return {
                "recordingMixerName": instance.recordingMixerName.name,
                "attrs": {
                    "interfaceName": instance.recordingMixerName.interfaceName,
                    "providerId": instance.recordingMixerName.providerId,
                },
            }
        else:
            return {
                "recordingMixerName": instance.recordingMixerName.name,
                "attrs": {"providerId": instance.recordingMixerName.providerId},
            }

    def get_playbackMixerName(self, instance):
        return {
            "playbackMixerName": instance.playbackMixerName.name,
            "attrs": {"providerId": instance.playbackMixerName.providerId},
        }

    def get_PromptConfiguration(self, instance):
        promptsUrl = f"{getattr(instance.script, 'pk', 0)}_script.xml"

        return {
            "promptsUrl": promptsUrl,
            "InstructionsFont": {"family": "SansSerif"},
            "PromptFont": {"family": "SansSerif"},
            "DescriptionFont": {"family": "SansSerif"},
            "automaticPromptPlay": "false",
            "PromptBeep": {"beepGainRatio": "1.0"},
        }

    def get_Speakers(self, instance):
        return {"speakersUrl": f"{instance.pk}_speakers.xml"}

    class Meta:
        model = Project
        fields = (
            "name",
            "recordingMixerName",
            "playbackMixerName",
            "RecordingConfiguration",
            "PromptConfiguration",
            "Speakers",
        )


class SpeakerSerializer(serializers.ModelSerializer):
    sex = serializers.SerializerMethodField()
    informedConsents = serializers.CharField(default=None)

    def get_sex(self, obj):
        return obj.get_sex_display()

    def get_dateOfBirthString(self, obj):
        return f"{obj.dateOfBirth.strftime('%-d %b %Y')}"

    class Meta:
        model = Speaker
        exclude = ("email", "project", "is_primary")


class RecPromptSerializer(serializers.ModelSerializer):
    recprompt = serializers.SerializerMethodField()
    recinstructions = serializers.CharField(source="get_recinstructions_display")

    class Meta:
        model = RecPrompt
        exclude = ("script", "mediaitem")

    def get_recprompt(self, instance):
        return {
            "mediaitem": {
                "mediaitem": instance.mediaitem,
                "attrs": {"languageISO639code": instance.script.language},
            }
        }


class RecordingSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecPrompt
        fields = ("id", "mediaitem", "recording", "script")

    def validate_recording(self, value):
        """
        Check that the project that this recording belongs to is not already archived.
        """
        if self.instance.script.project.archive:
            raise serializers.ValidationError(
                "This project has been archived and may not be amended"
            )
        return value


def placeholder_script_data(count=10):
    return {
        "script": {
            "attrs": {"id": "0"},
            "recordingscript": {
                "section": {
                    "attrs": {"name": "placeholder", "speakerdisplay": "false"},
                    "section": [
                        {
                            "attrs": {"itemcode": f"item{i:04d}"},
                            "recprompt": {"mediaitem": None},
                        }
                        for i in range(count)
                    ],
                }
            },
        }
    }


class ScriptSerializer(serializers.ModelSerializer):
    script = serializers.SerializerMethodField()

    def get_recordings(self, instance):
        data = RecPromptSerializer(instance.recprompts.all(), many=True).data
        recordings = []

        for recording in data:
            recprompt = {
                "recprompt": recording["recprompt"],
                "attrs": {
                    "finalsilence": str(recording["finalsilence"]),
                    "itemcode": f"{recording['id']:010}",
                },
            }
            if recording["recinstructions"]:
                recprompt = {
                    **{"recinstructions": recording["recinstructions"]},
                    **recprompt,
                }
            recordings.append(recprompt)
        return recordings

    def get_script(self, instance):
        return {
            "recordingscript": {
                "section": {
                    "section": self.get_recordings(instance),
                    "attrs": {
                        "name": f"script_{instance.id}",
                        "promptphase": "recording",
                        "speakerdisplay": "true",
                    },
                },
            },
            "attrs": {
                "id": f"script_{instance.id}",
            },
        }

    class Meta:
        model = Script
        exclude = ("id", "language")
