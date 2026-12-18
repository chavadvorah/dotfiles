:- use_module('../src/{{ident}}').

:- begin_tests({{ident}}).

test(greeting) :-
    greeting('Ada', Greeting),
    assertion(Greeting == 'Hello, Ada!').

:- end_tests({{ident}}).
