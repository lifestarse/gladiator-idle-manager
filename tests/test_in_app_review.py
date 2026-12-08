# Build: 1
"""game.play.in_app_review with pyjnius faked: the request listener must
implement the GMS Tasks interface (review 2.x) and stay referenced until
Play calls it back."""
import sys
import types


class _Task:
    def __init__(self, ok=True):
        self.ok = ok
        self.listeners = []

    def isSuccessful(self):
        return self.ok

    def getResult(self):
        return "review-info"

    def addOnCompleteListener(self, listener):
        self.listeners.append(listener)


class _Manager:
    def __init__(self):
        self.task = _Task()
        self.launched = []

    def requestReviewFlow(self):
        return self.task

    def launchReviewFlow(self, activity, info):
        self.launched.append(info)


def test_review_listener_uses_gms_tasks_and_is_held(monkeypatch):
    manager = _Manager()
    classes = {
        "org.kivy.android.PythonActivity": types.SimpleNamespace(mActivity=object()),
        "com.google.android.play.core.review.ReviewManagerFactory":
            types.SimpleNamespace(create=lambda activity: manager),
    }
    jnius = types.ModuleType("jnius")
    jnius.autoclass = classes.__getitem__
    jnius.PythonJavaClass = object
    jnius.java_method = lambda sig: (lambda fn: fn)
    monkeypatch.setitem(sys.modules, "jnius", jnius)

    from game.play import in_app_review
    in_app_review.maybe_show_review()

    (listener,) = manager.task.listeners
    assert listener.__javainterfaces__ == [
        "com/google/android/gms/tasks/OnCompleteListener"]
    assert listener in in_app_review._live_listeners   # survives GC
    listener.onComplete(manager.task)
    assert manager.launched == ["review-info"]
    assert listener not in in_app_review._live_listeners
