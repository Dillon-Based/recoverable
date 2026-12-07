# Dependencies are critical by default

Every Dependency reachable from a Business Service's entry point counts as a Critical Dependency unless the service catalog marks it non-critical with a written reason. We chose this over declaring critical Dependencies explicitly because an opt-in list silently leaves new Dependencies untested. With an opt-out, every new Dependency appears as an Untested Dependency until someone tests it or justifies excluding it, and that justification becomes evidence in its own right.
