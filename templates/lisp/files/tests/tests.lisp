(defpackage :{{kebab}}/tests
  (:use :cl :{{kebab}})
  (:export #:run-tests))
(in-package :{{kebab}}/tests)

(defvar *failures* 0)

(defmacro check (form)
  "Counts FORM as a failure (and prints it) when it's false."
  `(unless ,form
     (incf *failures*)
     (format t "FAILED: ~s~%" ',form)))

(defun run-tests ()
  (setf *failures* 0)
  (check (string= (greet "Ada") "Hello, Ada!"))
  (if (zerop *failures*)
      (format t "all tests passed~%")
      (uiop:quit 1)))
