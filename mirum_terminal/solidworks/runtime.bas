' ---------------------------------------------------------------- how the steps below are made
' Every Sub and Function here takes an argument. SolidWorks runs the last Sub without one, which is main.
' Lengths come in millimetres and angles in degrees; SolidWorks itself works in metres and radians.

Dim App As Object
Dim Part As Object
Dim Doing As String
Dim StepName As String
Dim StepCount As Long
Dim StepsDone As Long
Dim Halted As Boolean
Dim Skipped As Boolean
Dim Notes As String
Dim NoteCount As Long
Dim AskSize As Boolean
Dim Trace As String

Dim FeatureNames() As String
Dim Features() As Object
Dim FeatureCount As Long

Dim BodyNames() As String
Dim BodyKeys() As Variant
Dim BodyCount As Long
Dim Before As Variant
Dim LastFeature As Object

Dim Sketch As Object
Dim SketchPlane As String
Dim SketchOffset As Double
Dim ToSketch As Object
Dim Across As Boolean
Dim Sides() As Object
Dim SideCount As Long
Dim CornerU() As Double
Dim CornerV() As Double
Dim CornerCount As Long
Dim SketchUp() As Boolean
Dim SketchLinks As Long

Dim LinkNames() As String
Dim LinkTexts() As String
Dim LinkWas() As Double
Dim LinkCount As Long

Dim WantKind() As String
Dim WantX() As Double
Dim WantY() As Double
Dim WantZ() As Double
Dim WantA() As Double
Dim WantB() As Double
Dim WantC() As Double
Dim WantCount As Long

' ---------------------------------------------------------------- messages

Sub Note(ByVal text As String)
    NoteCount = NoteCount + 1
    Notes = Notes & vbCrLf & "- " & text
    Tell "note: " & text
End Sub

Sub Tell(ByVal text As String)
    Trace = Trace & text & vbCrLf
End Sub

Sub Halt(ByVal text As String)
    If Not Halted Then
        Halted = True
        Note "Stopped at step """ & StepName & """: " & text
    End If
End Sub

Sub Begin(ByVal id As String)
    StepName = id
    Doing = "starting the step"
    Skipped = False
    Tell "step " & id
    Set LastFeature = Newest("")
    Before = AllKeys(0)
End Sub

Sub Done(ByVal n As Long)
    If Not Halted And Not Skipped Then
        StepsDone = StepsDone + 1
    End If
End Sub

Sub Unsupported(ByVal id As String, ByVal why As String)
    StepName = id
    Halt why
End Sub

' ---------------------------------------------------------------- the new part

Function PartTemplate(ByVal n As Long) As String
    Dim k As Long
    Dim path As String
    PartTemplate = ""
    ' 8 is where SolidWorks keeps the default part template. The loop finds it if a version moved it.
    For k = -1 To 40
        path = ""
        On Error Resume Next
        If k = -1 Then
            path = App.GetUserPreferenceStringValue(8)
        Else
            path = App.GetUserPreferenceStringValue(k)
        End If
        On Error GoTo 0
        If LCase(Right(path, 7)) = ".prtdot" Then
            PartTemplate = path
            Exit Function
        End If
    Next k
End Function

Sub Start(ByVal count As Long)
    Dim path As String
    StepCount = count
    StepName = "new part"
    Doing = "opening a new part"
    Set App = Application.SldWorks
    path = PartTemplate(0)
    Set Part = Nothing
    On Error Resume Next
    If path <> "" Then
        Set Part = App.NewDocument(path, 0, 0, 0)
    End If
    If Part Is Nothing Then
        Set Part = App.NewPart
    End If
    On Error GoTo 0
    If Part Is Nothing Then
        Halt "SolidWorks did not open a new part. Choose a default part template in Tools > Options > Default Templates, then run this again."
        Exit Sub
    End If
    Millimetres 0
    ' Stops the box that asks for a value each time a dimension is added.
    AskSize = App.GetUserPreferenceToggle(10)
    App.SetUserPreferenceToggle 10, False
End Sub

' Equations read a plain number in the units of the part, and a new part has the units of its template, such as inches.
' 263 is the unit system of a part and 5 millimetres, grams, seconds. 47 is the unit of length alone, and 0 millimetres.
Sub Millimetres(ByVal n As Long)
    Dim ok As Boolean
    Doing = "setting the units"
    Tell "length unit " & Part.LengthUnit
    On Error Resume Next
    ok = Part.Extension.SetUserPreferenceInteger(263, 0, 5)
    If Part.LengthUnit <> 0 Then
        ok = Part.Extension.SetUserPreferenceInteger(47, 0, 0)
    End If
    If Part.LengthUnit <> 0 Then
        Part.SetUnits 0, 1, 0, 2, False
    End If
    If Part.LengthUnit <> 0 Then
        Part.LengthUnit = 0
    End If
    On Error GoTo 0
    Tell "length unit now " & Part.LengthUnit
    If Part.LengthUnit <> 0 Then
        Note "The part is not in millimetres, so its equations may not work. Choose a millimetre part template in Tools > Options > Default Templates, then run this again."
    End If
End Sub

Sub Restore(ByVal n As Long)
    On Error Resume Next
    App.SetUserPreferenceToggle 10, AskSize
    Part.SketchManager.AddToDB = False
End Sub

' ---------------------------------------------------------------- features

Function Newest(ByVal kind As String) As Object
    Dim f As Object
    Set Newest = Nothing
    Set f = Part.FirstFeature
    Do While Not f Is Nothing
        If kind = "" Then
            Set Newest = f
        ElseIf f.GetTypeName2 = kind Then
            Set Newest = f
        End If
        Set f = f.GetNextFeature
    Loop
End Function

' The feature a call made. Some calls give nothing back although they worked.
Function Made(ByVal given As Object) As Object
    Dim f As Object
    Set Made = given
    If given Is Nothing Then
        Set f = Newest("")
        If f.Name <> LastFeature.Name Then
            Set Made = f
        End If
    End If
End Function

Sub Keep(ByVal id As String, ByVal f As Object)
    On Error Resume Next
    f.Name = id
    On Error GoTo 0
    FeatureCount = FeatureCount + 1
    ReDim Preserve FeatureNames(FeatureCount)
    ReDim Preserve Features(FeatureCount)
    ReDim Preserve SketchUp(FeatureCount)
    FeatureNames(FeatureCount) = id
    Set Features(FeatureCount) = f
End Sub

Function FeatureIndex(ByVal id As String) As Long
    Dim k As Long
    FeatureIndex = 0
    For k = 1 To FeatureCount
        If FeatureNames(k) = id Then
            FeatureIndex = k
        End If
    Next k
End Function

Sub Remove(ByVal f As Object)
    Dim ok As Boolean
    Part.ClearSelection2 True
    ok = f.Select2(False, 0)
    ok = Part.Extension.DeleteSelection2(0)
    Part.ClearSelection2 True
End Sub

Sub SelectFeature(ByVal id As String, ByVal more As Boolean, ByVal mark As Long)
    Dim ok As Boolean
    ok = Features(FeatureIndex(id)).Select2(more, mark)
    If Not ok Then
        Tell "could not select " & id
    End If
End Sub

' ---------------------------------------------------------------- planes and axes

' Where a transform of SolidWorks takes the point x, y, z (metres). Worked out here and not by the MathUtility of
' SolidWorks, which may give no point back when a macro hands it the numbers.
Function Moved(ByVal t As Object, ByVal x As Double, ByVal y As Double, ByVal z As Double) As Variant
    Dim a As Variant
    Dim p(2) As Double
    Dim k As Long
    a = t.ArrayData
    For k = 0 To 2
        p(k) = (x * a(k) + y * a(3 + k) + z * a(6 + k)) * a(12) + a(9 + k)
    Next k
    Moved = p
End Function

' How far along its own direction a plane lies, and which way it faces: 1, 2 or 3 for X, Y or Z. 0 when it is none of
' them, or when SolidWorks does not say.
Function PlaneFaces(ByVal f As Object, ByRef along As Double) As Long
    Dim plane As Object
    Dim t As Object
    Dim o As Variant
    Dim n As Variant
    Dim k As Long
    PlaneFaces = 0
    Doing = "reading a plane"
    Set plane = f.GetSpecificFeature2
    If plane Is Nothing Then
        Tell "nothing behind the plane " & f.Name
        Exit Function
    End If
    Set t = plane.Transform
    If t Is Nothing Then
        Tell "no place given for the plane " & f.Name
        Exit Function
    End If
    o = Moved(t, 0, 0, 0)
    n = Moved(t, 0, 0, 1)
    For k = 0 To 2
        If Abs(Abs(n(k) - o(k)) - 1) < 0.000001 Then
            PlaneFaces = k + 1
            along = o(k)
        End If
    Next k
    Tell "plane " & f.Name & " faces " & PlaneFaces & " at " & along
End Function

Function AxisOf(ByVal plane As String) As Long
    AxisOf = 3
    If plane = "YZ" Then
        AxisOf = 1
    End If
    If plane = "XZ" Then
        AxisOf = 2
    End If
End Function

' Front, Top or Right, found by where it faces, because its name depends on the language of SolidWorks. If SolidWorks does
' not say where its planes are, their order in a new part tells them apart: Front, Top, Right.
Function BasePlane(ByVal axis As Long) As Object
    Dim f As Object
    Dim inOrder As Object
    Dim along As Double
    Dim count As Long
    Set BasePlane = Nothing
    Set inOrder = Nothing
    count = 0
    Set f = Part.FirstFeature
    Do While Not f Is Nothing
        If f.GetTypeName2 = "RefPlane" Then
            count = count + 1
            If count = 4 - axis Then
                Set inOrder = f
            End If
            If PlaneFaces(f, along) = axis Then
                If Abs(along) < 0.00000001 Then
                    Set BasePlane = f
                    Exit Function
                End If
            End If
        End If
        Set f = f.GetNextFeature
    Loop
    Tell "base plane " & axis & " taken by its order"
    Set BasePlane = inOrder
End Function

' A plane at a distance from Front, Top or Right. "at" is the coordinate it must have.
Function OffsetPlane(ByVal id As String, ByVal axis As Long, ByVal at As Double, ByVal expr As String) As Object
    Dim f As Object
    Dim made1 As Object
    Dim along As Double
    Dim turn As Long
    Dim ok As Boolean
    Set OffsetPlane = Nothing
    For turn = 1 To 2
        Part.ClearSelection2 True
        ok = BasePlane(axis).Select2(False, 0)
        Doing = "making a plane"
        If (at < 0) = (turn = 1) Then
            Set made1 = Part.FeatureManager.InsertRefPlane(264, Abs(at) / 1000, 0, 0, 0, 0)
        Else
            Set made1 = Part.FeatureManager.InsertRefPlane(8, Abs(at) / 1000, 0, 0, 0, 0)
        End If
        Set f = Newest("RefPlane")
        If f.Name <> LastFeature.Name Then
            If PlaneFaces(f, along) = axis Then
                If Abs(along - at / 1000) < 0.0000001 Then
                    Keep id, f
                    Drive f, Abs(at) / 1000, expr, False
                    Set OffsetPlane = f
                    Exit Function
                End If
            End If
            Remove f
        End If
    Next turn
End Function

Sub MakeAxis(ByVal id As String, ByVal first As Long, ByVal second As Long)
    Dim ok As Boolean
    StepName = id
    Part.ClearSelection2 True
    ok = BasePlane(first).Select2(False, 0)
    ok = BasePlane(second).Select2(True, 0)
    Doing = "making the axis"
    ok = Part.InsertAxis2(True)
    If Newest("RefAxis") Is Nothing Then
        Halt "SolidWorks did not make the axis."
        Exit Sub
    End If
    Keep id, Newest("RefAxis")
    Part.ClearSelection2 True
End Sub

' ---------------------------------------------------------------- sketches

Function World(ByVal u As Double, ByVal v As Double, ByVal n As Double) As Variant
    Dim p(2) As Double
    If SketchPlane = "XY" Then
        p(0) = u / 1000
        p(1) = v / 1000
        p(2) = n / 1000
    ElseIf SketchPlane = "YZ" Then
        p(0) = n / 1000
        p(1) = u / 1000
        p(2) = v / 1000
    Else
        p(0) = u / 1000
        p(1) = 0 - n / 1000
        p(2) = v / 1000
    End If
    World = p
End Function

' Where a point of the design falls in the open sketch.
Function OnSketch(ByVal u As Double, ByVal v As Double) As Variant
    Dim w As Variant
    w = World(u, v, SketchOffset)
    OnSketch = Moved(ToSketch, w(0), w(1), w(2))
End Function

Sub SketchOn(ByVal id As String, ByVal plane As String, ByVal offset As Double, ByVal planeName As String, ByVal expr As String)
    Dim basis As Object
    Dim ok As Boolean
    Dim a As Variant
    Dim b As Variant
    Dim w As Variant
    Dim at As Double
    Begin id
    SketchPlane = plane
    SketchOffset = offset
    SideCount = 0
    CornerCount = 0
    SketchLinks = LinkCount
    at = offset
    If plane = "XZ" Then
        at = 0 - offset
    End If
    If offset = 0 Then
        Set basis = BasePlane(AxisOf(plane))
    Else
        Set basis = OffsetPlane(planeName, AxisOf(plane), at, expr)
    End If
    If basis Is Nothing Then
        Halt "SolidWorks did not give the plane for this sketch."
        Exit Sub
    End If
    Part.ClearSelection2 True
    ok = basis.Select2(False, 0)
    Doing = "opening the sketch"
    Part.SketchManager.InsertSketch True
    Set Sketch = Part.SketchManager.ActiveSketch
    If Sketch Is Nothing Then
        Halt "SolidWorks did not open a sketch."
        Exit Sub
    End If
    Set ToSketch = Sketch.ModelToSketchTransform
    a = OnSketch(0, 0)
    b = OnSketch(1000, 0)
    Across = Abs(b(0) - a(0)) > 0.5
    If Abs(a(2)) > 0.0000001 Then
        Halt "the sketch is not on the plane it was meant for."
        Exit Sub
    End If
    w = World(0, 0, offset + 1000)
    b = Moved(ToSketch, w(0), w(1), w(2))
    FeatureCount = FeatureCount + 1
    ReDim Preserve FeatureNames(FeatureCount)
    ReDim Preserve Features(FeatureCount)
    ReDim Preserve SketchUp(FeatureCount)
    FeatureNames(FeatureCount) = id
    SketchUp(FeatureCount) = b(2) > 0
    Part.ClearSelection2 True
    Part.SketchManager.AddToDB = True
End Sub

Sub Corner(ByVal u As Double, ByVal v As Double)
    CornerCount = CornerCount + 1
    ReDim Preserve CornerU(CornerCount)
    ReDim Preserve CornerV(CornerCount)
    CornerU(CornerCount) = u
    CornerV(CornerCount) = v
End Sub

Sub AddSide(ByVal made1 As Object)
    If made1 Is Nothing Then
        Halt "SolidWorks did not draw side " & (SideCount + 1) & " of the sketch."
        Exit Sub
    End If
    SideCount = SideCount + 1
    ReDim Preserve Sides(SideCount)
    Set Sides(SideCount) = made1
End Sub

Sub LineSide(ByVal first As Long, ByVal second As Long)
    Dim a As Variant
    Dim b As Variant
    Doing = "drawing a line"
    If Halted Then
        Exit Sub
    End If
    a = OnSketch(CornerU(first), CornerV(first))
    b = OnSketch(CornerU(second), CornerV(second))
    AddSide Part.SketchManager.CreateLine(a(0), a(1), 0, b(0), b(1), 0)
End Sub

Sub ArcSide(ByVal first As Long, ByVal u As Double, ByVal v As Double, ByVal second As Long)
    Dim a As Variant
    Dim b As Variant
    Dim m As Variant
    Doing = "drawing an arc"
    If Halted Then
        Exit Sub
    End If
    a = OnSketch(CornerU(first), CornerV(first))
    b = OnSketch(CornerU(second), CornerV(second))
    m = OnSketch(u, v)
    AddSide Part.SketchManager.Create3PointArc(a(0), a(1), 0, b(0), b(1), 0, m(0), m(1), 0)
End Sub

Sub CircleSide(ByVal u As Double, ByVal v As Double, ByVal radius As Double)
    Dim c As Variant
    Doing = "drawing a circle"
    If Halted Then
        Exit Sub
    End If
    c = OnSketch(u, v)
    AddSide Part.SketchManager.CreateCircleByRadius(c(0), c(1), 0, radius / 1000)
End Sub

' The points of the open sketch at one place. Gives how many there are.
Function PointsAt(ByVal u As Double, ByVal v As Double, ByRef found() As Object) As Long
    Dim all As Variant
    Dim p As Variant
    Dim k As Long
    Dim n As Long
    n = 0
    p = OnSketch(u, v)
    all = Sketch.GetSketchPoints2
    If IsArray(all) Then
        For k = LBound(all) To UBound(all)
            If Abs(all(k).X - p(0)) + Abs(all(k).Y - p(1)) < 0.0000002 Then
                n = n + 1
                ReDim Preserve found(n)
                Set found(n) = all(k)
            End If
        Next k
    End If
    PointsAt = n
End Function

' Ties the ends of neighbouring sides together, so that they move as one corner.
Sub JoinCorners(ByVal n As Long)
    Dim j As Long
    Dim k As Long
    Dim count As Long
    Dim ok As Boolean
    Dim found() As Object
    Doing = "joining the corners of the sketch"
    If Halted Then
        Exit Sub
    End If
    Part.SketchManager.AddToDB = False
    For k = 1 To CornerCount
        count = PointsAt(CornerU(k), CornerV(k), found)
        If count > 1 Then
            Part.ClearSelection2 True
            For j = 1 To count
                ok = found(j).Select4(True, Nothing)
            Next j
            Part.SketchAddConstraints "sgMERGEPOINTS"
        End If
    Next k
    Part.ClearSelection2 True
End Sub

' Keeps a side level (the same v at both ends) or upright (the same u).
Sub KeepStraight(ByVal side As Long, ByVal level As Boolean)
    Dim ok As Boolean
    Doing = "keeping a side straight"
    If Halted Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    ok = Sides(side).Select4(False, Nothing)
    If level = Across Then
        Part.SketchAddConstraints "sgHORIZONTAL2D"
    Else
        Part.SketchAddConstraints "sgVERTICAL2D"
    End If
    Part.ClearSelection2 True
End Sub

Function Origin(ByVal n As Long) As Object
    Dim f As Object
    Dim points As Variant
    Set Origin = Nothing
    Set f = Part.FirstFeature
    Do While Not f Is Nothing
        If f.GetTypeName2 = "OriginProfileFeature" Then
            points = f.GetSpecificFeature2.GetSketchPoints2
            If IsArray(points) Then
                Set Origin = points(LBound(points))
            End If
            Exit Function
        End If
        Set f = f.GetNextFeature
    Loop
End Function

' The size from the origin to a point of the sketch, along u or v. At zero there is no size to give, so the point is
' lined up with the origin instead. "which" tells apart points in one place, such as the centres of two arcs.
Sub Place(ByVal u As Double, ByVal v As Double, ByVal alongU As Boolean, ByVal which As Long, ByVal expr As String)
    Dim found() As Object
    Dim ok As Boolean
    Dim shown As Object
    Dim at As Double
    Dim w As Variant
    Dim flat As Boolean
    Doing = "sizing the sketch"
    If Halted Then
        Exit Sub
    End If
    If PointsAt(u, v, found) < which Then
        Tell "no point to size at " & u & ", " & v
        Exit Sub
    End If
    at = v
    If alongU Then
        at = u
    End If
    flat = (alongU = Across)
    Part.ClearSelection2 True
    ok = found(which).Select4(False, Nothing)
    ok = Origin(0).Select4(True, Nothing)
    If Abs(at) < 0.0000001 Then
        If flat Then
            Part.SketchAddConstraints "sgVERTICALPOINTS2D"
        Else
            Part.SketchAddConstraints "sgHORIZONTALPOINTS2D"
        End If
    Else
        w = World(u / 2 + 3, v / 2 + 3, SketchOffset)
        If flat Then
            Set shown = Part.AddHorizontalDimension2(w(0), w(1), w(2))
        Else
            Set shown = Part.AddVerticalDimension2(w(0), w(1), w(2))
        End If
        SketchSize shown, Abs(at) / 1000, expr
    End If
    Part.ClearSelection2 True
End Sub

Sub CircleSize(ByVal u As Double, ByVal v As Double, ByVal diameter As Double, ByVal expr As String)
    Dim ok As Boolean
    Dim w As Variant
    Doing = "sizing a circle"
    If Halted Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    ok = Sides(1).Select4(False, Nothing)
    w = World(u + diameter, v + diameter, SketchOffset)
    SketchSize Part.AddDimension2(w(0), w(1), w(2)), diameter / 1000, expr
    Part.ClearSelection2 True
End Sub

Function DimensionOf(ByVal shown As Object) As Object
    Set DimensionOf = Nothing
    On Error Resume Next
    Set DimensionOf = shown.GetDimension2(0)
    If DimensionOf Is Nothing Then
        Set DimensionOf = shown.GetDimension
    End If
End Function

Sub SketchSize(ByVal shown As Object, ByVal reads As Double, ByVal expr As String)
    Dim d As Object
    If shown Is Nothing Then
        Tell "a size was not added"
        Exit Sub
    End If
    Set d = DimensionOf(shown)
    If Abs(d.SystemValue - reads) > 0.0000001 Then
        Tell "a size reads " & d.SystemValue & " and not " & reads
        Exit Sub
    End If
    If expr <> "" Then
        AddLink d.Name, expr, d.SystemValue
    End If
End Sub

Sub EndSketch(ByVal n As Long)
    Dim f As Object
    Dim k As Long
    Doing = "closing the sketch"
    If Halted Then
        Exit Sub
    End If
    Part.SketchManager.AddToDB = False
    Part.ClearSelection2 True
    Part.SketchManager.InsertSketch True
    Set f = Newest("ProfileFeature")
    If f Is Nothing Then
        Halt "SolidWorks did not keep the sketch."
        Exit Sub
    End If
    On Error Resume Next
    f.Name = StepName
    On Error GoTo 0
    Set Features(FeatureCount) = f
    ' The sizes were added before the sketch had its name.
    For k = SketchLinks + 1 To LinkCount
        If InStr(LinkNames(k), "@") = 0 Then
            LinkNames(k) = LinkNames(k) & "@" & f.Name
        End If
    Next k
    Part.ClearSelection2 True
End Sub

' ---------------------------------------------------------------- bodies

' A body is known by its volume and the place of its centre, because SolidWorks makes a new one at each step.
Function KeyOf(ByVal body As Object) As Variant
    Dim m As Variant
    Dim key(3) As Double
    m = body.GetMassProperties(1)
    key(0) = m(3)
    key(1) = m(0)
    key(2) = m(1)
    key(3) = m(2)
    KeyOf = key
End Function

Function AllKeys(ByVal n As Long) As Variant
    Dim bodies As Variant
    Dim keys() As Variant
    Dim k As Long
    Dim count As Long
    count = 0
    ReDim keys(0)
    bodies = Part.GetBodies2(0, False)
    If IsArray(bodies) Then
        For k = LBound(bodies) To UBound(bodies)
            count = count + 1
            ReDim Preserve keys(count)
            keys(count) = KeyOf(bodies(k))
        Next k
    End If
    AllKeys = keys
End Function

Function SameKey(ByVal a As Variant, ByVal b As Variant) As Boolean
    SameKey = False
    If Abs(a(0) - b(0)) <= 0.000001 * Abs(a(0)) Then
        If Abs(a(1) - b(1)) + Abs(a(2) - b(2)) + Abs(a(3) - b(3)) < 0.000001 Then
            SameKey = True
        End If
    End If
End Function

Function BodyIndex(ByVal id As String) As Long
    Dim k As Long
    BodyIndex = 0
    For k = 1 To BodyCount
        If BodyNames(k) = id Then
            BodyIndex = k
        End If
    Next k
End Function

Sub KeepBodies(ByVal id As String, ByVal keys As Variant)
    Dim k As Long
    k = BodyIndex(id)
    If k = 0 Then
        BodyCount = BodyCount + 1
        ReDim Preserve BodyNames(BodyCount)
        ReDim Preserve BodyKeys(BodyCount)
        k = BodyCount
    End If
    BodyNames(k) = id
    BodyKeys(k) = keys
End Sub

' Marks the bodies that have the keys of one step, one body for each key, and gives how many there are.
Function MarkBodies(ByVal bodies As Variant, ByVal id As String, ByRef taken() As Boolean, ByRef found() As Object) As Long
    Dim keys As Variant
    Dim key As Variant
    Dim used() As Boolean
    Dim j As Long
    Dim k As Long
    Dim n As Long
    n = 0
    keys = BodyKeys(BodyIndex(id))
    ReDim used(UBound(keys))
    For j = LBound(bodies) To UBound(bodies)
        key = KeyOf(bodies(j))
        For k = 1 To UBound(keys)
            If Not used(k) And Not taken(j) Then
                If SameKey(keys(k), key) Then
                    used(k) = True
                    taken(j) = True
                    n = n + 1
                    ReDim Preserve found(n)
                    Set found(n) = bodies(j)
                End If
            End If
        Next k
    Next j
    MarkBodies = n
End Function

' The bodies a step left behind, as they are now. A body that is used twice has a copy in the very same place, so "other"
' names the step whose bodies are spoken for.
Function BodiesOf(ByVal id As String, ByVal other As String, ByRef found() As Object) As Long
    Dim bodies As Variant
    Dim taken() As Boolean
    Dim n As Long
    BodiesOf = 0
    bodies = Part.GetBodies2(0, False)
    If IsArray(bodies) Then
        ReDim taken(UBound(bodies))
        If other <> "" Then
            n = MarkBodies(bodies, other, taken, found)
        End If
        BodiesOf = MarkBodies(bodies, id, taken, found)
    End If
End Function

' What is there now, less what was there before the step and was not used up by it ("a" and "b" name what was).
Function NewKeys(ByVal a As String, ByVal b As String) As Variant
    Dim now1 As Variant
    Dim gone() As Boolean
    Dim fresh() As Boolean
    Dim keys() As Variant
    Dim spent As Variant
    Dim id As String
    Dim turn As Long
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Doing = "measuring the bodies"
    now1 = AllKeys(0)
    ReDim gone(UBound(Before))
    ReDim fresh(UBound(now1))
    For turn = 1 To 2
        id = a
        If turn = 2 Then
            id = b
        End If
        If id <> "" Then
            spent = BodyKeys(BodyIndex(id))
            For j = 1 To UBound(spent)
                For k = 1 To UBound(Before)
                    If Not gone(k) Then
                        If SameKey(spent(j), Before(k)) Then
                            gone(k) = True
                            Exit For
                        End If
                    End If
                Next k
            Next j
        End If
    Next turn
    For k = 1 To UBound(now1)
        fresh(k) = True
    Next k
    For j = 1 To UBound(Before)
        If Not gone(j) Then
            For k = 1 To UBound(now1)
                If fresh(k) Then
                    If SameKey(Before(j), now1(k)) Then
                        fresh(k) = False
                        Exit For
                    End If
                End If
            Next k
        End If
    Next j
    n = 0
    ReDim keys(0)
    For k = 1 To UBound(now1)
        If fresh(k) Then
            n = n + 1
            ReDim Preserve keys(n)
            keys(n) = now1(k)
        End If
    Next k
    NewKeys = keys
End Function

' Whether bodies have the volume (mm3) and the centre (mm) that Mirum measured in its own copy of the part.
Function Fits(ByVal keys As Variant, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double) As Boolean
    Dim v As Double
    Dim cx As Double
    Dim cy As Double
    Dim cz As Double
    Dim k As Long
    Fits = False
    For k = 1 To UBound(keys)
        v = v + keys(k)(0)
        cx = cx + keys(k)(0) * keys(k)(1)
        cy = cy + keys(k)(0) * keys(k)(2)
        cz = cz + keys(k)(0) * keys(k)(3)
    Next k
    If v > 0 Then
        Tell "volume " & v * 1000000000# & " (Mirum " & volume & "), centre " & cx / v * 1000 & " " & cy / v * 1000 & " " & cz / v * 1000 & " (Mirum " & x & " " & y & " " & z & ")"
        If Abs(v * 1000000000# - volume) <= slack Then
            If Abs(cx / v * 1000 - x) <= reach And Abs(cy / v * 1000 - y) <= reach And Abs(cz / v * 1000 - z) <= reach Then
                Fits = True
            End If
        End If
    End If
End Function

Sub SelectBodies(ByVal id As String, ByVal mark As Long, ByVal other As String)
    Dim found() As Object
    Dim data As Object
    Dim ok As Boolean
    Dim k As Long
    Dim n As Long
    Doing = "selecting bodies"
    n = BodiesOf(id, other, found)
    For k = 1 To n
        Set data = Part.SelectionManager.CreateSelectData
        data.Mark = mark
        ok = found(k).Select2(True, data)
    Next k
    If n = 0 Then
        Halt "the body of step """ & id & """ is not there."
    End If
End Sub

' Ends a step that gives bodies: names it, checks it and says so when it is not what Mirum made.
Sub Finish(ByVal id As String, ByVal f As Object, ByVal keys As Variant, ByVal good As Boolean)
    Keep id, f
    KeepBodies id, keys
    If Not good Then
        Note "Step """ & id & """ does not have the volume or the place that it has in Mirum. Check it."
    End If
    Part.ClearSelection2 True
End Sub

' ---------------------------------------------------------------- extrude and revolve

Sub Extrude(ByVal id As String, ByVal profile As String, ByVal depth As Double, ByVal expr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim back As Boolean
    Dim good As Boolean
    Begin id
    For turn = 1 To 3
        back = (SketchUp(FeatureIndex(profile)) = (turn = 2))
        Part.ClearSelection2 True
        SelectFeature profile, False, 0
        Doing = "making the extrude"
        Set f = Part.FeatureManager.FeatureExtrusion3(True, False, back, 0, 0, depth / 1000, 0, False, False, False, False, 0, 0, False, False, False, False, False, True, True, 0, 0, False)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the extrude."
            Exit Sub
        End If
        keys = NewKeys("", "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If good Or turn = 3 Then
            Exit For
        End If
        Remove f
    Next turn
    Finish id, f, keys, good
    Drive f, depth / 1000, expr, False
End Sub

Sub Revolve(ByVal id As String, ByVal profile As String, ByVal axis As String, ByVal angle As Double, ByVal expr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim turned As Double
    Dim good As Boolean
    Begin id
    turned = angle * Atn(1) / 45
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectFeature profile, False, 0
        SelectFeature axis, True, 16
        Doing = "making the revolve"
        Set f = Part.FeatureManager.FeatureRevolve2(True, True, False, False, turn = 2, False, 0, 0, turned, 0, False, False, 0, 0, 0, 0, 0, False, True, True)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the revolve."
            Exit Sub
        End If
        keys = NewKeys("", "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If good Or turn = 3 Then
            Exit For
        End If
        Remove f
    Next turn
    Finish id, f, keys, good
    Drive f, turned, expr, False
End Sub

' ---------------------------------------------------------------- patterns

Sub PatternAround(ByVal id As String, ByVal target As String, ByVal axis As String, ByVal count As Long, ByVal angle As Double, ByVal countExpr As String, ByVal angleExpr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim turned As Double
    Dim good As Boolean
    Begin id
    turned = angle * Atn(1) / 45
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectFeature axis, False, 1
        SelectBodies target, 256, ""
        Doing = "making the pattern"
        Set f = Part.FeatureManager.FeatureCircularPattern5(count, turned, turn = 2, "NULL", False, False, False, False, False, False, 1, 0, "NULL", False)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the pattern."
            Exit Sub
        End If
        keys = NewKeys(target, "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If good Or turn = 3 Then
            Exit For
        End If
        Remove f
    Next turn
    Finish id, f, keys, good
    Drive f, count, countExpr, False
    Drive f, turned, angleExpr, False
End Sub

Sub PatternAlong(ByVal id As String, ByVal target As String, ByVal axis As String, ByVal count As Long, ByVal spacing As Double, ByVal countExpr As String, ByVal spacingExpr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim good As Boolean
    Begin id
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectFeature axis, False, 1
        SelectBodies target, 256, ""
        Doing = "making the pattern"
        Set f = Part.FeatureManager.FeatureLinearPattern5(count, spacing / 1000, 1, 0, turn = 2, False, "NULL", "NULL", False, False, False, False, False, False, False, False, False, False, 0, 0, False, False)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the pattern."
            Exit Sub
        End If
        keys = NewKeys(target, "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If good Or turn = 3 Then
            Exit For
        End If
        Remove f
    Next turn
    Finish id, f, keys, good
    Drive f, count, countExpr, False
    Drive f, spacing / 1000, spacingExpr, False
End Sub

' ---------------------------------------------------------------- joining and cutting bodies

' "how" is what SolidWorks calls the three kinds of Combine: 15903 adds, 15902 takes away, 15901 keeps what is shared.
Sub Combine(ByVal id As String, ByVal how As Long, ByVal target As String, ByVal tool As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim mains() As Object
    Dim others() As Object
    Dim list() As Object
    Dim given As Variant
    Dim n As Long
    Dim m As Long
    Dim k As Long
    Begin id
    Part.ClearSelection2 True
    If how = 15902 Then
        SelectBodies target, 1, ""
    Else
        SelectBodies target, 2, ""
    End If
    SelectBodies tool, 2, target
    If Halted Then
        Exit Sub
    End If
    Doing = "combining the bodies"
    Set f = Part.FeatureManager.InsertCombineFeature(how, Nothing, Nothing)
    Set f = Made(f)
    If f Is Nothing Then
        ' The other documented way: the bodies themselves instead of a selection.
        Part.ClearSelection2 True
        n = BodiesOf(target, "", mains)
        m = BodiesOf(tool, target, others)
        If how = 15902 Then
            ReDim list(m - 1)
            For k = 1 To m
                Set list(k - 1) = others(k)
            Next k
            given = list
            Set f = Part.FeatureManager.InsertCombineFeature(how, mains(1), (given))
        Else
            ReDim list(n + m - 1)
            For k = 1 To n
                Set list(k - 1) = mains(k)
            Next k
            For k = 1 To m
                Set list(n + k - 1) = others(k)
            Next k
            given = list
            Set f = Part.FeatureManager.InsertCombineFeature(how, Nothing, (given))
        End If
        Set f = Made(f)
    End If
    If f Is Nothing Then
        Halt "SolidWorks did not combine the bodies."
        Exit Sub
    End If
    keys = NewKeys(target, tool)
    Finish id, f, keys, volume < 0 Or Fits(keys, volume, x, y, z, slack, reach)
End Sub

' A second body in the same place, for a design that uses one body twice.
Sub CopyBody(ByVal id As String, ByVal source As String)
    Dim f As Object
    Dim keys As Variant
    Begin id
    Part.ClearSelection2 True
    SelectBodies source, 1, ""
    Set f = Part.FeatureManager.InsertMoveCopyBody2(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, True, 1)
    Set f = Made(f)
    keys = NewKeys("", "")
    If f Is Nothing Or UBound(keys) = 0 Then
        Halt "SolidWorks did not copy the body of step """ & source & """, which this design uses twice."
        Exit Sub
    End If
    Finish id, f, keys, True
End Sub

' ---------------------------------------------------------------- edges and faces

Sub Want(ByVal kind As String, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal a As Double, ByVal b As Double, ByVal c As Double)
    WantCount = WantCount + 1
    ReDim Preserve WantKind(WantCount)
    ReDim Preserve WantX(WantCount)
    ReDim Preserve WantY(WantCount)
    ReDim Preserve WantZ(WantCount)
    ReDim Preserve WantA(WantCount)
    ReDim Preserve WantB(WantCount)
    ReDim Preserve WantC(WantCount)
    WantKind(WantCount) = kind
    WantX(WantCount) = x / 1000
    WantY(WantCount) = y / 1000
    WantZ(WantCount) = z / 1000
    WantA(WantCount) = a
    WantB(WantCount) = b
    WantC(WantCount) = c
End Sub

' How well two directions agree: 1 for the same, -1 for opposite.
Function Agree(ByVal a As Double, ByVal b As Double, ByVal c As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double) As Double
    Dim size As Double
    Agree = 0
    size = Sqr((a * a + b * b + c * c) * (x * x + y * y + z * z))
    If size > 0 Then
        Agree = (a * x + b * y + c * z) / size
    End If
End Function

Function EdgeIs(ByVal e As Object, ByVal k As Long) As Boolean
    Dim p As Variant
    Dim d As Variant
    EdgeIs = False
    p = e.GetClosestPointOn(WantX(k), WantY(k), WantZ(k))
    If Abs(p(0) - WantX(k)) + Abs(p(1) - WantY(k)) + Abs(p(2) - WantZ(k)) < 0.000001 Then
        d = e.Evaluate2(p(3), 1)
        EdgeIs = Abs(Agree(d(3), d(4), d(5), WantA(k), WantB(k), WantC(k))) > 0.999999
    End If
End Function

Function FaceIs(ByVal f As Object, ByVal k As Long) As Boolean
    Dim p As Variant
    Dim n As Variant
    Dim s As Double
    FaceIs = False
    p = f.GetClosestPointOn(WantX(k), WantY(k), WantZ(k))
    If WantKind(k) = "point" Then
        FaceIs = Abs(p(0) - WantX(k)) + Abs(p(1) - WantY(k)) + Abs(p(2) - WantZ(k)) < 0.000001
        Exit Function
    End If
    ' A flat face in a plane, whether or not the point is inside it.
    n = f.Normal
    s = Agree(n(0), n(1), n(2), WantA(k), WantB(k), WantC(k))
    If WantKind(k) = "either" Then
        s = Abs(s)
    End If
    If s > 0.999999 Then
        FaceIs = Abs((p(0) - WantX(k)) * n(0) + (p(1) - WantY(k)) * n(1) + (p(2) - WantZ(k)) * n(2)) < 0.000001
    End If
End Function

Function SelectedCount(ByVal n As Long) As Long
    SelectedCount = Part.SelectionManager.GetSelectedObjectCount2(-1)
End Function

' Adds one edge or face to the selection, by whichever of the three documented ways works.
Sub SelectThing(ByVal thing As Object, ByVal kind As String, ByVal k As Long)
    Dim data As Object
    Dim one(0) As Object
    Dim given As Variant
    Dim ok As Boolean
    Dim n As Long
    Dim was As Long
    was = SelectedCount(0)
    On Error Resume Next
    Set data = Part.SelectionManager.CreateSelectData
    data.Mark = 1
    ok = thing.Select4(True, data)
    If SelectedCount(0) = was Then
        Set one(0) = thing
        given = one
        n = Part.Extension.MultiSelect2((given), True, data)
    End If
    If SelectedCount(0) = was Then
        ok = Part.Extension.SelectByID2("", kind, WantX(k), WantY(k), WantZ(k), True, 1, Nothing, 0)
    End If
End Sub

' Selects every wanted edge or face of the body of "target". False when one of them is not there.
Function SelectWanted(ByVal target As String, ByVal kind As String) As Boolean
    Dim found() As Object
    Dim things As Variant
    Dim taken() As Boolean
    Dim here As Boolean
    Dim hit As Boolean
    Dim b As Long
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Doing = "selecting edges or faces"
    SelectWanted = True
    Part.ClearSelection2 True
    n = BodiesOf(target, "", found)
    If n = 0 Then
        SelectWanted = False
        Exit Function
    End If
    If kind = "EDGE" Then
        things = found(1).GetEdges
    Else
        things = found(1).GetFaces
    End If
    ReDim taken(UBound(things))
    For k = 1 To WantCount
        hit = False
        For j = LBound(things) To UBound(things)
            If kind = "EDGE" Then
                here = EdgeIs(things(j), k)
            Else
                here = FaceIs(things(j), k)
            End If
            If here Then
                hit = True
                If Not taken(j) Then
                    taken(j) = True
                    b = SelectedCount(0)
                    SelectThing things(j), kind, k
                    If SelectedCount(0) = b Then
                        hit = False
                    End If
                End If
            End If
        Next j
        If Not hit Then
            Tell "missing " & kind & " at " & WantX(k) * 1000 & " " & WantY(k) * 1000 & " " & WantZ(k) * 1000
            SelectWanted = False
        End If
    Next k
End Function

' A rounding, bevel or shell that did not work leaves a part that is still worth having, so the rest goes on.
Sub Skip(ByVal id As String, ByVal target As String, ByVal what As String)
    Part.ClearSelection2 True
    KeepBodies id, BodyKeys(BodyIndex(target))
    WantCount = 0
    Skipped = True
    Note "SolidWorks did not make the " & what & " """ & id & """. Add it by hand; the steps after it were made without it."
End Sub

' "what" is fillet, chamfer or shell. Chamfers have three spellings, tried until one gives the right volume.
Sub Dress(ByVal id As String, ByVal what As String, ByVal target As String, ByVal size As Double, ByVal expr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim zero As Variant
    Dim kind As String
    Dim turn As Long
    Dim last As Long
    Dim d As Double
    Dim good As Boolean
    Begin id
    d = size / 1000
    zero = 0
    kind = "EDGE"
    last = 1
    If what = "shell" Then
        kind = "FACE"
        last = 2
    End If
    If what = "chamfer" Then
        last = 3
    End If
    For turn = 1 To last
        If Not SelectWanted(target, kind) Then
            Skip id, target, what
            Exit Sub
        End If
        Set f = Nothing
        If what = "fillet" Then
            Set f = Part.FeatureManager.FeatureFillet3(195, d, 0, 0, 0, 0, 0, zero, zero, zero, zero, zero, zero, zero)
        ElseIf what = "shell" Then
            Part.InsertFeatureShell d, turn = 2
        ElseIf turn = 1 Then
            Set f = Part.FeatureManager.InsertFeatureChamfer(4, 2, d, 0, d, d, d, 0)
        ElseIf turn = 2 Then
            Set f = Part.FeatureManager.InsertFeatureChamfer(4, 16, d, 0, d, d, d, 0)
        Else
            Set f = Part.FeatureManager.InsertFeatureChamfer(4, 1, d, Atn(1), 0, 0, 0, 0)
        End If
        Set f = Made(f)
        good = False
        If Not f Is Nothing Then
            keys = NewKeys(target, "")
            good = Fits(keys, volume, x, y, z, slack, reach)
            If good Or turn = last Then
                Exit For
            End If
            Remove f
        End If
    Next turn
    If f Is Nothing Then
        Skip id, target, what
        Exit Sub
    End If
    WantCount = 0
    Finish id, f, keys, good
    Drive f, d, expr, True
End Sub

' ---------------------------------------------------------------- sweeps and lofts

Sub Sweep(ByVal id As String, ByVal profile As String, ByVal path As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Begin id
    Part.ClearSelection2 True
    SelectFeature profile, False, 1
    SelectFeature path, True, 4
    Set f = Part.FeatureManager.InsertProtrusionSwept4(False, False, 0, False, False, 0, 0, False, 0, 0, 0, 0, False, True, True, 0, True, False, 0, 0)
    Set f = Made(f)
    If f Is Nothing Then
        Halt "SolidWorks did not make the sweep."
        Exit Sub
    End If
    keys = NewKeys("", "")
    Finish id, f, keys, Fits(keys, volume, x, y, z, slack, reach)
End Sub

' One outline of a loft, picked at its first corner so that the outlines line up. The point is in millimetres.
Sub Through(ByVal profile As String, ByVal x As Double, ByVal y As Double, ByVal z As Double)
    Dim was As Long
    Dim ok As Boolean
    was = SelectedCount(0)
    ok = Part.Extension.SelectByID2(Features(FeatureIndex(profile)).Name, "SKETCH", x / 1000, y / 1000, z / 1000, True, 1, Nothing, 0)
    If SelectedCount(0) = was Then
        SelectFeature profile, True, 1
    End If
End Sub

Sub BeginLoft(ByVal id As String)
    Begin id
    Part.ClearSelection2 True
End Sub

Sub Loft(ByVal id As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Set f = Part.FeatureManager.InsertProtrusionBlend2(False, True, False, 1, 0, 0, 1, 1, True, True, False, 0, 0, 0, False, True, True, 0)
    Set f = Made(f)
    If f Is Nothing Then
        Halt "SolidWorks did not make the loft."
        Exit Sub
    End If
    keys = NewKeys("", "")
    Finish id, f, keys, volume < 0 Or Fits(keys, volume, x, y, z, slack, reach)
End Sub

' ---------------------------------------------------------------- sizes that follow each other

Sub AddLink(ByVal name As String, ByVal expr As String, ByVal was As Double)
    LinkCount = LinkCount + 1
    ReDim Preserve LinkNames(LinkCount)
    ReDim Preserve LinkTexts(LinkCount)
    ReDim Preserve LinkWas(LinkCount)
    LinkNames(LinkCount) = name
    LinkTexts(LinkCount) = expr
    LinkWas(LinkCount) = was
End Sub

' Finds the size of a feature that now has the value "reads", to be tied to a formula when all the steps are there.
Sub Drive(ByVal f As Object, ByVal reads As Double, ByVal expr As String, ByVal every As Boolean)
    Dim shown As Object
    Dim d As Object
    Dim hit As Boolean
    Doing = "looking for a size to link"
    If Halted Or expr = "" Then
        Exit Sub
    End If
    hit = False
    Set shown = f.GetFirstDisplayDimension
    Do While Not shown Is Nothing
        Set d = DimensionOf(shown)
        If Not d Is Nothing Then
            If every Or Not hit Then
                If Abs(d.SystemValue - reads) <= 0.000000001 + 0.000000001 * Abs(reads) Then
                    If InStr(d.FullName & "@", "@" & f.Name & "@") > 0 Then
                        If Not Linked(d.Name & "@" & f.Name) Then
                            AddLink d.Name & "@" & f.Name, expr, d.SystemValue
                            hit = True
                        End If
                    End If
                End If
            End If
        End If
        Set shown = f.GetNextDisplayDimension(shown)
    Loop
    If Not hit Then
        Tell "no size of " & f.Name & " reads " & reads
    End If
End Sub

Function Linked(ByVal name As String) As Boolean
    Dim k As Long
    Linked = False
    For k = 1 To LinkCount
        If LinkNames(k) = name Then
            Linked = True
        End If
    Next k
End Function

' One equation. False when SolidWorks did not take it.
Function Equation(ByVal name As String, ByVal expr As String) As Boolean
    Dim list As Object
    Dim n As Long
    Doing = "adding an equation"
    Set list = Part.GetEquationMgr
    n = list.GetCount
    n = list.Add2(-1, """" & name & """ = " & expr, False)
    Equation = n >= 0
    If n < 0 Then
        Tell "equation refused: " & name & " = " & expr
    End If
End Function

' A named size of the design, such as "wall", in Tools > Equations.
Sub NamedSize(ByVal name As String, ByVal expr As String)
    If Halted Then
        Exit Sub
    End If
    StepName = name
    If Not Equation(name, expr) Then
        Note "The size """ & name & """ was not added to the equations."
    End If
End Sub

' Ties the sizes of the steps to the named sizes, rebuilds, and undoes it all if that changed the part.
Sub LinkSizes(ByVal final As String, ByVal named As Long)
    Dim list As Object
    Dim found() As Object
    Dim k As Long
    Dim n As Long
    Dim refused As Long
    Dim ok As Boolean
    Dim now1 As Double
    Dim culprit As String
    Doing = "linking the sizes"
    If Halted Or named = 0 Then
        Exit Sub
    End If
    StepName = "equations"
    refused = 0
    For k = 1 To LinkCount
        If Not Equation(LinkNames(k), LinkTexts(k)) Then
            refused = refused + 1
        End If
    Next k
    Set list = Part.GetEquationMgr
    n = list.EvaluateAll
    ok = Part.ForceRebuild3(False)
    culprit = ""
    For k = 1 To LinkCount
        now1 = Part.Parameter(LinkNames(k)).SystemValue
        If Abs(now1 - LinkWas(k)) > 0.00000001 + 0.00000001 * Abs(LinkWas(k)) Then
            Tell "equation moved " & LinkNames(k) & " = " & LinkTexts(k) & " from " & LinkWas(k) & " to " & now1
            If culprit = "" Then
                culprit = " The first size that moved is " & LinkNames(k) & "."
            End If
        End If
    Next k
    If BodiesOf(final, "", found) = 0 Then
        For k = list.GetCount - 1 To 0 Step -1
            n = list.Delete(k)
        Next k
        For k = 1 To LinkCount
            Part.Parameter(LinkNames(k)).SystemValue = LinkWas(k)
        Next k
        ok = Part.ForceRebuild3(False)
        Note "The equations changed the part, so they were taken out. The steps are right, but their sizes do not follow each other." & culprit
    ElseIf refused > 0 Then
        Note refused & " sizes do not follow the named sizes, because SolidWorks refused their equations."
    End If
End Sub

' ---------------------------------------------------------------- the end

Sub HideHelpers(ByVal n As Long)
    Dim k As Long
    Dim ok As Boolean
    Dim kind As String
    On Error Resume Next
    For k = 1 To FeatureCount
        kind = Features(k).GetTypeName2
        If kind = "RefPlane" Or kind = "RefAxis" Then
            ok = Features(k).Select2(False, 0)
            Part.BlankRefGeom
        End If
    Next k
    Part.ClearSelection2 True
    Part.ShowNamedView2 "", 7
    Part.ViewZoomtofit2
End Sub

' What happened, beside the macro, for whoever has to find out why a step differs.
Sub WriteTrace(ByVal n As Long)
    Dim path As String
    On Error Resume Next
    path = App.GetCurrentMacroPathName
    If path <> "" Then
        Open path & ".txt" For Output As #1
        Print #1, "SolidWorks " & App.RevisionNumber
        Print #1, Trace
        Close #1
    End If
End Sub

Sub Report(ByVal title As String, ByVal final As String)
    Dim text As String
    Dim found() As Object
    Dim n As Long
    Restore 0
    If Not Part Is Nothing Then
        HideHelpers 0
    End If
    If Not Halted Then
        n = UBound(AllKeys(0))
        If n > 1 Then
            Note "The part holds " & n & " bodies, because the design leaves some unused. The finished one is """ & final & """."
        End If
    End If
    text = title & ": " & StepsDone & " of " & StepCount & " steps rebuilt in SolidWorks."
    If NoteCount = 0 Then
        text = text & vbCrLf & vbCrLf & "Every step has the volume and the place that it has in Mirum. Save the part to keep it."
    Else
        text = text & vbCrLf & Notes
    End If
    Tell text
    WriteTrace 0
    If Len(text) > 1000 Then
        text = Left(text, 990) & " ..."
    End If
    MsgBox text
End Sub

Sub Broke(ByVal why As String)
    Halt why & " (while " & Doing & ")"
End Sub
