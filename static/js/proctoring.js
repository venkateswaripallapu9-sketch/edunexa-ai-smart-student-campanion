/*
 * EduNexa Quiz Proctoring
 *
 * Detects:
 * 1. Tab switching / leaving the quiz tab
 * 2. Copy operations
 * 3. Webcam access
 *
 * Violation rules:
 * - 1st violation -> recorded, quiz continues
 * - 2nd violation -> recorded, quiz automatically submitted
 */

(function () {
    "use strict";

    // ==================================================
    // CONFIGURATION
    // ==================================================

    const config = window.QUIZ_PROCTORING || {};

    const quizId = config.quizId;
    const violationUrl = config.violationUrl;

    let violationCount =
        Number(config.initialCount || 0);

    let submitting = false;

    let lastTabEventAt = 0;

    const TAB_EVENT_COOLDOWN = 1000;


    // ==================================================
    // CHECK CONFIGURATION
    // ==================================================

    if (!quizId || !violationUrl) {

        console.error(
            "Quiz Proctoring: Missing quizId or violationUrl."
        );

        return;
    }


    // ==================================================
    // UPDATE VIOLATION COUNTER
    // ==================================================

    function updateViolationCounter() {

        const counter =
            document.getElementById("violation-count");

        if (counter) {

            counter.textContent =
                String(violationCount);
        }
    }


    // ==================================================
    // FIND QUIZ FORM
    // ==================================================

    function getQuizForm() {

        let form =
            document.querySelector(
                'form[action*="/submit"]'
            );

        if (form) {
            return form;
        }

        form =
            document.querySelector("#quiz-form");

        if (form) {
            return form;
        }

        return document.querySelector("form");
    }


    // ==================================================
    // AUTO SUBMIT
    // ==================================================

    function autoSubmit() {

        if (submitting) {
            return;
        }

        submitting = true;

        console.warn(
            "Quiz Proctoring: Maximum violations reached."
        );


        const message =
            document.getElementById(
                "proctoring-message"
            );


        if (message) {

            message.textContent =
                "Maximum violations reached. Submitting quiz...";

            message.style.display = "block";
        }


        const form = getQuizForm();


        if (!form) {

            console.error(
                "Quiz Proctoring: Quiz form not found."
            );

            return;
        }


        /*
         * Native form submission.
         */
        HTMLFormElement.prototype.submit.call(form);
    }


    // ==================================================
    // REPORT VIOLATION TO FLASK
    // ==================================================

    async function reportViolation(type) {

        if (submitting) {
            return;
        }


        try {

            const response =
                await fetch(
                    violationUrl,
                    {
                        method: "POST",

                        headers: {
                            "Content-Type":
                                "application/json",

                            "X-Requested-With":
                                "XMLHttpRequest"
                        },

                        credentials: "same-origin",

                        body: JSON.stringify({
                            type: type
                        })
                    }
                );


            if (!response.ok) {

                console.error(
                    "Quiz Proctoring: Server returned",
                    response.status
                );

                return;
            }


            const data =
                await response.json();


            violationCount =
                Number(
                    data.violation_count ??
                    (violationCount + 1)
                );


            updateViolationCounter();


            /*
             * Auto-submit after second violation.
             */
            if (
                data.auto_submit === true ||
                violationCount > 1
            ) {

                autoSubmit();
            }


        } catch (error) {

            console.error(
                "Quiz Proctoring: Could not record violation.",
                error
            );
        }
    }


    // ==================================================
    // COPY DETECTION
    // ==================================================

    document.addEventListener(
        "copy",
        function () {

            console.warn(
                "Quiz Proctoring: Copy detected."
            );

            reportViolation("copy");

        },
        true
    );


    // ==================================================
    // TAB SWITCH DETECTION
    // ==================================================

    document.addEventListener(
        "visibilitychange",
        function () {

            if (
                document.visibilityState !==
                "hidden"
            ) {
                return;
            }


            const now = Date.now();


            if (
                now - lastTabEventAt <
                TAB_EVENT_COOLDOWN
            ) {
                return;
            }


            lastTabEventAt = now;


            console.warn(
                "Quiz Proctoring: Tab switch detected."
            );


            reportViolation("tab_switch");

        },
        true
    );


    // ==================================================
    // WINDOW BLUR DETECTION
    // ==================================================

    window.addEventListener(
        "blur",
        function () {

            /*
             * If visibilitychange already detected it,
             * don't count the same action twice.
             */
            if (
                document.visibilityState ===
                "hidden"
            ) {
                return;
            }


            const now = Date.now();


            if (
                now - lastTabEventAt <
                TAB_EVENT_COOLDOWN
            ) {
                return;
            }


            lastTabEventAt = now;


            console.warn(
                "Quiz Proctoring: Window blur detected."
            );


            reportViolation("window_blur");

        },
        true
    );


    // ==================================================
    // WEBCAM PROCTORING
    // ==================================================

    async function startCamera() {

        const video =
            document.getElementById(
                "proctoring-camera"
            );

        const status =
            document.getElementById(
                "camera-status"
            );

        const errorBox =
            document.getElementById(
                "camera-error"
            );


        /*
         * Webcam elements are required.
         */
        if (!video) {

            console.error(
                "Proctoring: #proctoring-camera element not found."
            );

            return;
        }


        try {

            /*
             * Check browser support.
             */
            if (
                !navigator.mediaDevices ||
                !navigator.mediaDevices.getUserMedia
            ) {

                throw new Error(
                    "Webcam access is not supported by this browser."
                );
            }


            if (status) {

                status.textContent =
                    "Requesting camera...";

                status.style.color =
                    "#b45309";
            }


            console.log(
                "Proctoring: Requesting webcam permission..."
            );


            /*
             * Request webcam.
             */
            const stream =
                await navigator.mediaDevices.getUserMedia(
                    {
                        video: {
                            width: {
                                ideal: 1280
                            },

                            height: {
                                ideal: 720
                            },

                            facingMode: "user"
                        },

                        audio: false
                    }
                );


            console.log(
                "Proctoring: Camera permission granted."
            );


            console.log(
                "Proctoring: Video tracks:",
                stream.getVideoTracks()
            );


            /*
             * Attach camera stream to video.
             */
            video.srcObject = stream;


            /*
             * Start video playback.
             */
            try {

                await video.play();

            } catch (playError) {

                console.error(
                    "Proctoring: Video play error:",
                    playError
                );
            }


            if (status) {

                status.textContent =
                    "Camera Active";

                status.style.color =
                    "#15803d";
            }


            if (errorBox) {
                errorBox.style.display = "none";
            }


            console.log(
                "Proctoring: Webcam started successfully."
            );


        } catch (error) {

            console.error(
                "Proctoring: Webcam error:",
                error
            );


            if (status) {

                status.textContent =
                    "Camera Not Active";

                status.style.color =
                    "#b91c1c";
            }


            if (errorBox) {

                errorBox.style.display =
                    "block";


                if (
                    error.name ===
                    "NotAllowedError"
                ) {

                    errorBox.textContent =
                        "Camera permission was denied. Please allow camera access and reload the quiz.";


                } else if (
                    error.name ===
                    "NotFoundError"
                ) {

                    errorBox.textContent =
                        "No webcam was detected on this device.";


                } else if (
                    error.name ===
                    "NotReadableError"
                ) {

                    errorBox.textContent =
                        "The webcam is already being used by another application.";


                } else if (
                    error.name ===
                    "SecurityError"
                ) {

                    errorBox.textContent =
                        "The browser blocked webcam access because of the page security settings.";


                } else {

                    errorBox.textContent =
                        "Unable to start webcam: " +
                        error.name +
                        " - " +
                        error.message;
                }
            }
        }
    }


    // ==================================================
    // INITIALIZE
    // ==================================================

    updateViolationCounter();


    console.log(
        "Quiz Proctoring enabled."
    );

    console.log(
        "Quiz ID:",
        quizId
    );

    console.log(
        "Current violations:",
        violationCount
    );


    /*
     * Start webcam after page is fully loaded.
     */
    if (
        document.readyState ===
        "loading"
    ) {

        document.addEventListener(
            "DOMContentLoaded",
            function () {
                startCamera();
            }
        );

    } else {

        startCamera();
    }


})();