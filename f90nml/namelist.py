"""Fortran namelist interface.

The ``Namelist`` is a representation of a Fortran namelist and its contents in
a Python environment.

:copyright: Copyright 2014 Marshall Ward, see AUTHORS for details.
:license: Apache License, Version 2.0, see LICENSE for details.
"""
from __future__ import print_function

import copy
import itertools
import numbers
import os
import platform
try:
    from StringIO import StringIO   # Python 2.x
except ImportError:
    from io import StringIO         # Python 3.x
try:
    from collections import OrderedDict
except ImportError:
    from ordereddict import OrderedDict
try:
    basestring          # Python 2.x
except NameError:
    basestring = str    # Python 3.x
try:
    from collections.abc import KeysView    # Python 3.4+
    from collections.abc import ItemsView   # Python 3.4+
except ImportError:
    from collections import KeysView        # Python 2.7 - 3.3
    from collections import ItemsView       # Python 2.7 - 3.3


class _NamelistKeysView(KeysView):
    """Return the namelist's KeysView based on the Namelist iterator."""
    def __iter__(self):
        # This is faster, but requires Python 3.x
        # yield from self._mapping

        # This is slower but works in 2.7
        for key in self._mapping:
            yield key


class _NamelistItemsView(ItemsView):
    """Return the namelist's ItemsView based on the Namelist iterator."""
    def __iter__(self):
        for key in self._mapping:
            yield (key, self._mapping[key])


class Namelist(OrderedDict):
    """Representation of Fortran namelist in a Python environment.

    Namelists can be initialised as empty or with a pre-defined `dict` of
    `items`.  If an explicit default start index is required for `items`, then
    it can be initialised with the `default_start_index` input argument.

    In addition to the standard methods supported by `dict`, several additional
    methods and properties are provided for working with Fortran namelists.
    """

    class RepeatValue(object):
        """Container class for output using repeat counters."""

        def __init__(self, n, value):
            """Create the RepeatValue object."""
            self.repeats = n
            self.value = value

    def __init__(self, *args, **kwds):
        """Create the Namelist object."""
        s_args = list(args)

        # If using (unordered) dict, then resort the keys for reproducibility
        # NOTE: Python 3.7+ dicts are order-preserving.
        # FIXME: I need to drop this, no longer relevant.
        if (args and not isinstance(args[0], OrderedDict) and
                isinstance(args[0], dict)):
            s_args[0] = sorted(args[0].items())

        # Passing a Namelist through Namelist() will convert cogroup keyed
        #   values to lists.  To prevent this, we convert back to dicts.
        if args and isinstance(args[0], Namelist):
            s_args[0] = s_args[0].todict()

        # Assign the default start index
        self._default_start_index = kwds.pop('default_start_index', None)

        # Cogroup initialization
        # NOTE: Python 2.7 requires this happen before OrdereDict.__init__
        self._cogroups = {}

        # Initialize via OrderedDict
        super(Namelist, self).__init__(*s_args, **kwds)

        # Construct the cogroups based on the internal key values
        for nmlkey in self:
            key = nmlkey._key
            if key.startswith('_grp_'):
                grp = key[5:].rsplit('_', 1)[0]
                try:
                    self._cogroups[grp].append(key)
                except KeyError:
                    self._cogroups[grp] = [key]

        self.start_index = self.pop('_start_index', {})

        # Update the complex tuples as intrinsics
        # TODO: We are effectively setting these twice.  Instead, fetch these
        # from s_args rather than relying on Namelist to handle the content.
        if '_complex' in self:
            for key in self['_complex']:
                if all(isinstance(v, list) for v in self[key]):
                    self[key] = [complex(*v) for v in self[key]]
                else:
                    self[key] = complex(*self[key])
            self.pop('_complex')

        # Formatting properties
        self._column_width = 72
        self._indent = 4 * ' '
        self._end_comma = False
        self._uppercase = False
        self._float_format = ''
        self._logical_repr = {False: '.false.', True: '.true.'}
        self._index_spacing = False
        self._assign_spacing = True
        self._repeat_counter = False
        self._split_strings = False

        # Namelist group spacing flag
        self._newline = False

        # Check for pre-set indentation
        self.indent = self.pop('_indent', self.indent)

        # PyPy 2 is dumb and does not use __setitem__() inside __init__()
        # This loop will explicitly convert any internal dicts to Namelists.
        if (platform.python_implementation() == 'PyPy' and
                platform.python_version_tuple()[0] == '2'):
            for key, value in self.items():
                self[key] = value

    def __contains__(self, key):
        """Case-insensitive interface to OrderedDict."""
        lkey = key.lower()
        # NOTE: Only Python 2.7 requires the hasattr() test.
        #   I do not know why.  This needs more investigation.
        return (
            super(Namelist, self).__contains__(lkey)
            or (hasattr(self, '_cogroups') and lkey in self._cogroups)
        )

    def __delitem__(self, key):
        """Case-insensitive interface to OrderedDict."""
        lkey = key.lower()

        if isinstance(key, NmlKey):
            super(Namelist, self).__delitem__(key._key)
        elif lkey in self._cogroups:
            for gkey in self._cogroups[lkey]:
                super(Namelist, self).__delitem__(gkey)

            self._cogroups.pop(lkey)
        else:
            super(Namelist, self).__delitem__(lkey)

    def __getitem__(self, key):
        """Case-insensitive interface to OrderedDict."""
        if isinstance(key, NmlKey):
            return super(Namelist, self).__getitem__(key._key)
        elif isinstance(key, basestring):
            lkey = key.lower()

            if lkey in self._cogroups:
                return Cogroup(self, lkey)
            else:
                return super(Namelist, self).__getitem__(lkey)
        else:
            keyiter = iter(key)
            grp, var = next(keyiter).lower(), next(keyiter).lower()
            return super(Namelist, self).__getitem__(grp).__getitem__(var)

    def __iter__(self):
        """Implement iter(self)."""
        for key in super(Namelist, self).__iter__():
            yield NmlKey(key)

    # NOTE: Since we override __getitem__, we must also override get()
    def get(self, key, default=None):
        """Return the value for key if key is in the Namelist, else default."""
        pass

    def keys(self):
        """Return the namelist keys as a KeysView."""
        pass

    def items(self):
        """Return the namelist keys as an ItemsView."""
        return _NamelistItemsView(self)

    def __setitem__(self, key, value):
        """Case-insensitive interface to OrderedDict.

        Python dict inputs to the Namelist, such as derived types, are also
        converted into Namelists.
        """
        # Promote dicts to Namelists
        if isinstance(value, dict) and not isinstance(value, Namelist):
            value = Namelist(
                value,
                default_start_index=self.default_start_index
            )

        # Convert list of dicts to list of namelists
        elif is_nullable_list(value, dict):
            for i, v in enumerate(value):
                if isinstance(v, Namelist) or v is None:
                    value[i] = v
                else:
                    # value is a non-Namelist dict
                    value[i] = Namelist(
                        v,
                        default_start_index=self.default_start_index
                    )

        # Convert objects such as numpy.ndarray and pandas.Series to intrinsic
        # Python types. Also converts scalars, such as np.float64.
        if hasattr(value, "tolist"):
            value = value.tolist()

        if isinstance(value, Cogroup):
            for nml in value:
                self.add_cogroup(key, nml)
        elif isinstance(key, NmlKey):
            super(Namelist, self).__setitem__(key._key, value)
        else:
            lkey = key.lower()
            super(Namelist, self).__setitem__(lkey, value)

    def __str__(self):
        """Print the Fortran representation of the namelist.

        Currently this can only be applied to the full contents of the namelist
        file.  Indiviual namelist groups or values may not render correctly.
        """
        output = StringIO()
        if all(isinstance(v, Namelist) for v in self.values()):
            self._writestream(output)
        else:
            print(repr(self), file=output)

        nml_string = output.getvalue().rstrip()
        output.close()
        return nml_string

    # Format configuration

    @property
    def column_width(self):
        """Set the maximum number of characters per line of the namelist file.

        :type: ``int``
        :default: 72

        Tokens longer than ``column_width`` are allowed to extend past this
        limit.
        """
        pass

    @column_width.setter
    def column_width(self, width):
        """Validate and set the column width."""
        pass

    @property
    def default_start_index(self):
        """Set the default start index for vectors with no explicit index.

        :type: ``int``, ``None``
        :default: ``None``

        When the `default_start_index` is set, all vectors without an explicit
        start index are assumed to begin with `default_start_index`.  This
        index is shown when printing the namelist output.

        If set to `None`, then no start index is assumed and is left as
        implicit for any vectors undefined in `start_index`.
        """
        pass

    @default_start_index.setter
    def default_start_index(self, value):
        pass

    @property
    def end_comma(self):
        """Append commas to the end of namelist variable entries.

        :type: ``bool``
        :default: ``False``

        Fortran will generally disregard any commas separating variable
        assignments, and the default behaviour is to omit these commas from the
        output.  Enabling this flag will append commas at the end of the line
        for each variable assignment.
        """
        pass

    @end_comma.setter
    def end_comma(self, value):
        """Validate and set the comma termination flag."""
        pass

    @property
    def false_repr(self):
        """Set the string representation of logical false values.

        :type: ``str``
        :default: ``'.false.'``

        This is equivalent to the first element of ``logical_repr``.
        """
        pass

    @false_repr.setter
    def false_repr(self, value):
        """Validate and set the logical false representation."""
        pass

    @property
    def float_format(self):
        """Set the namelist floating point format.

        :type: ``str``
        :default: ``''``

        The property sets the format string for floating point numbers,
        following the format expected by the Python ``format()`` function.
        """
        pass

    @float_format.setter
    def float_format(self, value):
        """Validate and set the upper case flag."""
        pass

    @property
    def indent(self):
        r"""Set the whitespace indentation of namelist entries.

        :type: ``int``, ``str``
        :default: ``'    '`` (four spaces)

        This can be set to an integer, denoting the number of spaces, or to an
        explicit whitespace character, such as a tab (``\t``).
        """
        pass

    @indent.setter
    def indent(self, value):
        """Validate and set the indent width."""
        pass

    @property
    def index_spacing(self):
        """Apply a space between indexes of multidimensional vectors.

        :type: ``bool``
        :default: ``False``
        """
        pass

    @index_spacing.setter
    def index_spacing(self, value):
        """Validate and set the index_spacing flag."""
        pass

    @property
    def assign_spacing(self):
        """Apply a space before and after the `=` in an assignment.

        :type: ``bool``
        :default: ``True``
        """
        pass

    @assign_spacing.setter
    def assign_spacing(self, value):
        """Validate and set the assign_spacing flag."""
        pass

    # NOTE: This presumes that bools and ints are identical as dict keys
    @property
    def logical_repr(self):
        """Set the string representation of logical values.

        :type: ``dict``
        :default: ``{False: '.false.', True: '.true.'}``

        There are multiple valid representations of True and False values in
        Fortran.  This property sets the preferred representation in the
        namelist output.

        The properties ``true_repr`` and ``false_repr`` are also provided as
        interfaces to the elements of ``logical_repr``.
        """
        pass

    @logical_repr.setter
    def logical_repr(self, value):
        """Set the string representation of logical values."""
        pass

    @property
    def repeat_counter(self):
        """Return whether the namelist uses repeat counters for arrays.

        If True, then arrays with repeated values will use repeat tokens.  For
        example, the array ``[1, 2, 2, 2]`` will be written as ``1, 3*2``.

        :type: ``bool``
        :default: ``False``
        """
        pass

    @repeat_counter.setter
    def repeat_counter(self, value):
        """Set whether array output should be done in repeat form."""
        pass

    @property
    def split_strings(self):
        """Split strings at the ``column_width`` over multiple lines.

        :type: ``bool``
        :default: ``False``
        """
        pass

    @split_strings.setter
    def split_strings(self, value):
        """Validate and set the split_strings flag."""
        pass

    @property
    def start_index(self):
        """Set the starting index for each vector in the namelist.

        :type: ``dict``
        :default: ``{}``

        ``start_index`` is stored as a dict which contains the starting index
        for each vector saved in the namelist.  For the namelist ``vec.nml``
        shown below,

        .. code-block:: fortran

           &vec_nml
               a = 1, 2, 3
               b(0:2) = 0, 1, 2
               c(3:5) = 3, 4, 5
               d(:,:) = 1, 2, 3, 4
           /

        the ``start_index`` contents are

        .. code:: python

           >>> import f90nml
           >>> nml = f90nml.read('vec.nml')
           >>> nml['vec_nml'].start_index
           {'b': [0], 'c': [3], 'd': [None, None]}

        The starting index of ``a`` is absent from ``start_index``, since its
        starting index is unknown and its values cannot be assigned without
        referring to the corresponding Fortran source.
        """
        pass

    @start_index.setter
    def start_index(self, value):
        """Validate and set the vector start index."""
        pass

    @property
    def true_repr(self):
        """Set the string representation of logical true values.

        :type: ``str``
        :default: ``.true.``

        This is equivalent to the second element of ``logical_repr``.
        """
        pass

    @true_repr.setter
    def true_repr(self, value):
        """Validate and set the logical true representation."""
        pass

    @property
    def uppercase(self):
        """Print group and variable names in uppercase.

        :type: ``bool``
        :default: ``False``

        This is equivalent to the second element of ``logical_repr``.
        """
        pass

    @uppercase.setter
    def uppercase(self, value):
        """Validate and set the uppercase flag."""
        pass

    def write(self, nml_path, force=False, sort=False):
        """Write Namelist to a Fortran 90 namelist file.

        >>> nml = f90nml.read('input.nml')
        >>> nml.write('out.nml')
        """
        pass

    def create_cogroup(self, group_name):
        """Convert an existing namelist group to a cogroup."""
        pass

    def add_cogroup(self, key, val):
        """Append a duplicate group to the Namelist as a new group."""
        pass

    def patch(self, nml_patch):
        """Update the namelist from another partial or full namelist.

        This is different from the intrinsic `update()` method, which replaces
        a namelist section.  Rather, it updates the values within a section.
        """
        pass

    def groups(self):
        """Return an iterator that spans values with group and variable names.

        Elements of the iterator consist of a tuple containing two values.  The
        first is internal tuple containing the current namelist group and its
        variable name.  The second element of the returned tuple is the value
        associated with the current group and variable.
        """
        pass

    def _writestream(self, nml_file, sort=False):
        """Output Namelist to a streamable file object."""
        pass

    def _write_nmlgrp(self, grp_name, grp_vars, nml_file, sort=False):
        """Write namelist group to target file."""
        pass

    def _var_strings(self, v_name, v_values, v_idx=None, v_start=None):
        """Convert namelist variable to list of fixed-width strings."""
        pass

    def todict(self, complex_tuple=False):
        """Return a dict equivalent to the namelist.

        Since Fortran variables and names cannot start with the ``_``
        character, any keys starting with this token denote metadata, such as
        starting index.

        The ``complex_tuple`` flag is used to convert complex data into an
        equivalent 2-tuple, with metadata stored to flag the variable as
        complex.  This is primarily used to facilitate the storage of the
        namelist into an equivalent format which does not support complex
        numbers, such as JSON or YAML.
        """
        pass

    def _f90repr(self, value):
        """Convert primitive Python types to equivalent Fortran strings."""
        pass

    def _f90repeat(self, value):
        """Return a Fortran 90 representation of a repeated value."""
        pass

    def _f90bool(self, value):
        """Return a Fortran 90 representation of a logical value."""
        pass

    def _f90int(self, value):
        """Return a Fortran 90 representation of an integer."""
        pass

    def _f90float(self, value):
        """Return a Fortran 90 representation of a floating point number."""
        pass

    def _f90complex(self, value):
        """Return a Fortran 90 representation of a complex number."""
        pass

    def _f90str(self, value):
        """Return a Fortran 90 representation of a string."""
        pass


class Cogroup(list):
    """List of Namelist groups which share a common key.

    Although Namelists are organized as associative arrays, access is
    typically through a serial I/O data stream.  One consequence is that a
    namelist may contain multiple keys for different values.

    This object returns a list of namelist groups which use the same key.
    Internal keys correspond to the original ordering in the namelist.

    When an element of the list is updated, the corresponding namelist element
    is also updated.
    """

    def __init__(self, nml, key, *args, **kwds):
        """Generate list of Namelist cogroups linked to parent namelist."""
        self.nml = nml
        self.key = key

        grps = [self.nml[k] for k in self.keys]
        super(Cogroup, self).__init__(grps, **kwds)

    def __setitem__(self, index, value):
        """Set the namelist key at position index in the Cogroup to value.

        The Cogroup list contains references to its associated namelist.  When
        this Cogroup element value is assigned, it is also set in the namelist.
        """
        key = self.keys[index]
        self.nml[key] = value

    def __delitem__(self, index):
        """Delete the namelist key at position index in the Cogroup.

        The Cogroup list contains references to its associated namelist.  When
        an element is deleted from the Cogroup, it is passed to the namelist
        and deleted.
        """
        # First remove the actual key from the namelist
        nmlkey = self.keys[index]
        del self.nml[nmlkey]

        # Next update the namelist's internal cogroup record
        self.nml._cogroups[self.key].remove(nmlkey._key)
        if not self.nml._cogroups[self.key]:
            del self.nml._cogroups[self.key]

        # Finally, remove from this list
        super(Cogroup, self).__delitem__(index)

    def update(self, args):
        pass

    @property
    def keys(self):
        """Return the namelist keys in the cogroup."""
        pass


class NmlKey(str):
    """Create a new NmlKey object.

    An NmlKey is a str containing an internal key used to distinguish between
    duplicate keys in the namelist.
    """

    def __new__(cls, value='', *args, **kwargs):
        """Create and return a new NmlKey."""
        name = _cogroup_basename(value)
        tok = str.__new__(cls, name, *args)
        tok._key = value

        return tok


def _cogroup_basename(grp):
    """Return the cogroup name from the internal key."""
    pass


def is_nullable_list(val, vtype):
    """Return True if list contains either values of type `vtype` or None."""
    pass
