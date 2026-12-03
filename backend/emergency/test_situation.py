"""Emergency details page: the data feed, messages, map data, journey steps and status consistency."""
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import User
from ambulances.models import Ambulance
from hospitals.models import Hospital
from . import journey, services, situation
from .models import AmbulanceJourney
from .test_dispatch import DispatchTests as _Base

ROUTE = {"coords": [[-1.95, 30.06], [-1.951, 30.065], [-1.95, 30.07]], "distance_m": 1500, "duration_s": 200,
         "source": "test router"}


@override_settings(EMERGENCY_AUTO_DISPATCH=False)
class SituationTests(_Base):
    def feed(self, user=None, em=None):
        self.client.force_login(user or self.op)
        return self.client.get(reverse("situation_feed", args=[(em or self.em).pk]))

    def real_units(self):
        Ambulance.objects.update(location_is_simulated=False)

    def test_feed_permissions(self):
        self.assertEqual(self.feed(self.op).status_code, 200)
        self.assertEqual(self.feed(self.admin).status_code, 200)
        for name in ("patient1", "paramedic1"):
            self.assertEqual(self.feed(User.objects.get(username=name)).status_code, 403, name)
        self.assertEqual(self.feed(User.objects.get(username="chuk_staff"),
                                   self.new(self.p2)).status_code, 404)  # not their patient

    def test_before_assignment_map_shows_patient_and_hospitals_only(self):
        m = self.feed().json()["map"]
        self.assertEqual((m["patient"]["latitude"], m["ambulance"], m["hospital"]), (-1.95, None, None))
        self.assertEqual(len(m["hospitals"]), Hospital.objects.filter(is_active=True).count())

    def test_missing_gps_never_gives_coordinates(self):
        m = self.feed(em=self.new(self.p2, location_source="none")).json()["map"]["patient"]
        self.assertEqual((m["state"], m["latitude"]), ("unavailable", None))

    def test_after_dispatch(self):
        self.decide()
        self.send()
        d = self.feed().json()
        self.assertEqual(d["map"]["ambulance"]["plate"], self.amb.plate_number)
        self.assertTrue(d["map"]["ambulance"]["simulated"])
        self.assertIsNotNone(d["map"]["hospital"])
        self.assertEqual(d["map"]["hospitals"], [])
        self.assertIn("SIMULATED", d["statuses"]["journey"])
        done = [x["key"] for x in d["progress"] if x["at"]]
        self.assertEqual(done, ["assigned", "authorized"])  # nothing is ticked before it happened
        self.assertEqual(d["decisions"][0]["label"], "Ambulance required")

    def test_steps_and_statuses_to_completion(self):
        self.real_units()
        self.decide()
        self.send()
        for s in ("en_route", "on_scene", "transporting", "arrived", "completed"):
            self.post("status", {"status": s})
        d = self.feed(self.admin).json()
        self.assertTrue(all(x["at"] for x in d["progress"]))
        self.assertFalse(any(x["simulated"] for x in d["progress"]))
        self.assertEqual((d["statuses"]["response"], d["statuses"]["completion"]), ("Completed", "Completed"))
        self.assertIn("completed", d["statuses"]["assignment"])
        self.assertEqual(d["actions"], [])
        self.assertEqual(d["statuses"]["journey"], "Finished")
        self.assertIsNone(d["map"]["ambulance"]["pos"])  # it may be helping someone else now

    def test_manual_event_ends_the_simulation(self):
        self.decide()
        self.send()
        with mock.patch.object(journey, "fetch_route", side_effect=lambda a, b: {**ROUTE, "coords": [list(a), list(b)]}):
            journey.tick()
            self.assertTrue(AmbulanceJourney.objects.get().is_open)
            self.post("status", {"status": "on_scene"})
            journey.tick()
        self.assertEqual(AmbulanceJourney.objects.get().status, "CANCELLED")
        d = self.feed().json()
        steps = {x["key"]: x for x in d["progress"]}
        self.assertTrue(steps["en_route"]["simulated"])
        self.assertFalse(steps["on_scene"]["simulated"])
        self.assertNotIn("SIMULATED", d["statuses"]["journey"])
        self.assertIsNone(self.api.get(f"/api/journeys/by-emergency/{self.em.reference}/").data)

    def test_real_route_and_routing_failure(self):
        self.real_units()
        self.decide()
        self.send()
        cache.clear()
        url = reverse("route_feed", args=[self.em.pk])
        self.client.force_login(self.op)
        with mock.patch.object(journey, "fetch_route", return_value=dict(ROUTE)) as f:
            self.assertEqual(self.client.get(url).json()["coords"], ROUTE["coords"])
            self.client.get(url)
            self.assertEqual(f.call_count, 1)  # cached
        cache.clear()
        with mock.patch.object(journey, "fetch_route", side_effect=journey.RoutingError("down")):
            r = self.client.get(url).json()
        self.assertIsNone(r["coords"])
        self.assertIn("down", r["note"])

    def test_simulated_unit_gets_no_real_route(self):
        self.decide()
        self.send()
        with mock.patch.object(journey, "fetch_route") as f:
            self.assertIsNone(situation.route(type(self.em).objects.get(pk=self.em.pk))["coords"])
        f.assert_not_called()

    def test_crew_gps_is_real_and_stops_the_simulation(self):
        self.decide()
        self.send()
        crew = User.objects.get(username="paramedic1")
        Ambulance.objects.filter(driver=crew).update(driver=None)
        Ambulance.objects.filter(pk=self.amb.pk).update(driver=crew)
        api = APIClient()
        api.force_authenticate(crew)
        r = api.post("/api/ambulances/mine/location/", {"latitude": -1.96, "longitude": 30.05, "status": "available"},
                     format="json")
        self.assertEqual(r.status_code, 200, r.content)
        a = Ambulance.objects.get(pk=self.amb.pk)
        self.assertEqual((a.latitude, a.location_is_simulated), (-1.96, False))
        self.assertEqual(a.status, "dispatched")  # cannot free itself during an assignment
        self.assertEqual(AmbulanceJourney.objects.get().status, "CANCELLED")
        self.assertFalse(self.feed().json()["map"]["ambulance"]["simulated"])
        self.assertEqual(api.post("/api/ambulances/mine/location/", {"latitude": 0, "longitude": 0},
                                  format="json").status_code, 400)

    def test_only_dispatchers_change_ambulances_and_not_while_assigned(self):
        url = f"/api/ambulances/{self.amb.pk}/"
        api = APIClient()
        api.force_authenticate(User.objects.get(username="chuk_staff"))
        self.assertEqual(api.patch(url, {"status": "offline"}, format="json").status_code, 403)
        self.decide()
        self.send()
        self.assertEqual(self.api.patch(url, {"status": "available"}, format="json").status_code, 400)

    def test_conversation_both_ways(self):
        self.post("message", {"text": "Where does it hurt?"})
        api = APIClient()
        api.force_authenticate(self.p)
        self.post("message", {"text": "My leg"}, api=api)
        c = self.feed().json()["conversation"]
        self.assertEqual([(m["patient"], m["text"]) for m in c], [(False, "Where does it hurt?"), (True, "My leg")])
        self.assertEqual(c[0]["delivery"], ["saved in the app, not marked as read"])
        self.assertFalse(any("My leg" in e["note"] for e in self.feed().json()["events"]))

    def test_simulated_sms_is_never_called_sent(self):
        self.decide()
        self.send()
        sms = [n for n in self.feed().json()["notifications"] if n["channel"] == "SMS"]
        self.assertTrue(sms)
        self.assertFalse(any(n["status"] == "Sent" for n in sms))

    def test_unconfirmed_beds_are_not_shown(self):
        rec = self.feed().json()["recommendations"][0]
        self.assertEqual(rec["capacity"], "not confirmed in the last 24 hours")
        self.assertFalse(any("beds" in w for w in rec["why"]))
        Hospital.objects.filter(pk=rec["id"]).update(capacity_verified=True)
        self.assertIn("confirmed by the hospital", self.feed().json()["recommendations"][0]["capacity"])

    def test_note_is_saved_and_protected(self):
        self.assertEqual(self.post("note", {"text": "Gate is locked"}).status_code, 201)
        self.assertEqual(self.post("note", {"text": " "}).status_code, 400)
        api = APIClient()
        api.force_authenticate(self.p)
        self.assertEqual(self.post("note", {"text": "x"}, api=api).status_code, 403)
        self.assertIn("Note: Gate is locked", [e["note"] for e in self.feed().json()["events"]])

    def test_unfinished_verification_is_explained(self):
        self.assertTrue(self.feed().json()["verification_tasks"])

    def test_page_has_six_sections(self):
        self.client.force_login(self.op)
        r = self.client.get(reverse("emergency_detail", args=[self.em.pk]))
        for s in "abcdef":
            self.assertContains(r, f'id="sec-{s}"')
        self.assertContains(r, "Not provided")

    def test_hospital_staff_see_no_dispatch_or_delivery_records(self):
        self.decide()
        self.send(hospital=User.objects.get(username="chuk_staff").hospital_id)
        staff = User.objects.get(username="chuk_staff")
        d = self.feed(staff).json()
        self.assertEqual((d["notifications"], d["actions"]), ([], []))
        self.assertNotContains(self.client.get(reverse("emergency_detail", args=[self.em.pk])), "dsp-btn")

    def test_manual_status_still_validated(self):
        with self.assertRaises(ValueError):
            services.update_status(self.em, "arrived", self.op)


# the parent's own tests already run in test_dispatch.py
for _n in [n for n in dir(_Base) if n.startswith("test_")]:
    if _n not in SituationTests.__dict__:
        setattr(SituationTests, _n, None)
del _Base
